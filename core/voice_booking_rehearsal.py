"""Read-only, isolated adapter around Staff's actual appointment calendar.
Not an API endpoint; no production routing, patient lookup, or booking mutation.
"""
from datetime import date,datetime,timedelta,time
from zoneinfo import ZoneInfo
from django.db import transaction
from django.utils import timezone
from .appointment_views import _clinic_branches
from .forms import visit_appointment_time_choices
from .jalali import format_jalali
from .models import Branch,VisitAppointment,PhoneAssistantCallEvent,AuditLog
from deploy.asterisk.rose_advanced.rose_actions import Slot

TEHRAN=ZoneInfo("Asia/Tehran")
ACTOR={"rose":"lead-voice-rose","davoodi":"lead-voice-davoodi"}
class StaffCalendarReadOnly:
    def __init__(self,allowed_ids:tuple[int,...],*,mode:str):
        if mode!="isolated_rehearsal" or type(allowed_ids)is not tuple or not 1<=len(allowed_ids)<=20 or any(type(i)is not int or i<=0 for i in allowed_ids):
            raise ValueError("explicit isolated calendar scope required")
        self.allowed_ids=frozenset(allowed_ids)
    def _centers(self):
        return _clinic_branches().filter(pk__in=self.allowed_ids)
    def _day(self,raw):
        if type(raw)is not str:raise ValueError("exact ISO date required")
        day=date.fromisoformat(raw)
        if day.isoformat()!=raw:raise ValueError("noncanonical date")
        today=timezone.localtime(timezone.now(),TEHRAN).date()
        if not today<=day<=today+timedelta(days=30):raise ValueError("outside permitted calendar window")
        return day
    def centers(self):
        return tuple(self._centers().values_list("pk","name"))
    @staticmethod
    def _available(branch,day):
        if day.weekday()==4:return ()
        now=timezone.localtime(timezone.now(),TEHRAN)
        booked=set(VisitAppointment.objects.filter(branch=branch,appointment_date=day)
          .exclude(status__in=("cancelled","no_show")).values_list("appointment_time",flat=True))
        return tuple(Slot(branch.pk,branch.name,day.isoformat(),raw,jalali=format_jalali(day,persian_digits=False))
          for raw,_ in visit_appointment_time_choices()
          if (t:=datetime.strptime(raw,"%H:%M").time()) not in booked
          and (day!=now.date() or t>now.time()))
    def available(self,center_id:int,date_iso:str):
        day=self._day(date_iso)
        if type(center_id)is not int or center_id not in self.allowed_ids:raise ValueError("center not allowed")
        branch=self._centers().filter(pk=center_id).first()
        if not branch:raise ValueError("center not active")
        return self._available(branch,day)
    def final_check(self,slot:Slot):
        if type(slot)is not Slot or slot.center_id not in self.allowed_ids:return False
        try:day=self._day(slot.date_iso)
        except ValueError:return False
        with transaction.atomic():
            # The earlier booking pilot locks this actual Branch and DB uniqueness is
            # enforced by uniq_active_visit_appointment_slot. Here no slot is reserved.
            branch=self._centers().select_for_update().filter(pk=slot.center_id).first()
            if not branch:return False
            return slot in self._available(branch,day)

def actual_confirmed_bookings(day:date)->dict[str,int]:
    """Only actual answered call events linked to an existing booked appointment and the matching dedicated assistant actor.
    Dry-run responses have no appointment/event ID, so can never contribute.
    Counts confirmed/arrived/completed, not cancelled/no-show; distinct physical appointment per assistant.
    """
    if type(day)is not date:raise ValueError("local day required")
    start=datetime.combine(day,time.min,tzinfo=TEHRAN)
    stop=datetime.combine(day+timedelta(days=1),time.min,tzinfo=TEHRAN)
    events=PhoneAssistantCallEvent.objects.filter(answered=True,occurred_at__gte=start,occurred_at__lt=stop,
       appointment__status__in=("booked","arrived","completed"),
       appointment__source="call_center",appointment__created_by__is_active=False,
       appointment__created_by__is_superuser=False,appointment__created_by__is_staff=False)
    totals={}
    for assistant,actor in ACTOR.items():
        # A future real booking transaction must create this linked receipt as well
        # as VisitAppointment. An unverified manual event link can never count.
        receipts=set()
        for metadata in AuditLog.objects.filter(actor__username=actor,action="voice_booking",object_type="voice_request",
                created_at__gte=start,created_at__lt=stop).values_list("metadata",flat=True):
            if (type(metadata)is dict and metadata.get("assistant")==assistant and metadata.get("confirmed") is True
                and type(metadata.get("appointment_id"))is int and isinstance(metadata.get("call_id"),str)):
                receipts.add((metadata["call_id"],metadata["appointment_id"]))
        booked={pk for cid,pk in events.filter(assistant=assistant,appointment__created_by__username=actor)
                .values_list("call_id","appointment_id") if (str(cid),pk) in receipts}
        totals[assistant]=len(booked)
    return totals
