import uuid
from datetime import timedelta,datetime,time
from django.contrib.auth.models import User
from django.db import IntegrityError,transaction
from django.test import TestCase
from django.utils import timezone
from core.models import Branch,VisitAppointment,PhoneAssistantCallEvent,PhoneAssistantProspect,AuditLog
from core.voice_booking_rehearsal import StaffCalendarReadOnly,actual_confirmed_bookings,TEHRAN
from deploy.asterisk.rose_advanced.rose_actions import ActionSession,SlotConfirmation

class StaffVoiceBookingRehearsalTests(TestCase):
    def setUp(self):
        self.center=Branch.objects.create(name="مجموعه آزمایشی",is_active=True)
        self.other=Branch.objects.create(name="مجموعه دوم آزمایشی",is_active=True)
        self.today=timezone.localtime(timezone.now(),TEHRAN).date()
        self.day=self.today+timedelta(days=2)
        if self.day.weekday()==4:self.day+=timedelta(days=1)
        self.cal=StaffCalendarReadOnly((self.center.pk,),mode="isolated_rehearsal")
    def appointment(self,slot="10:00",status="booked",actor=None,center=None):
        return VisitAppointment.objects.create(branch=center or self.center,full_name="fixture",
          phone="09120000000",appointment_date=self.day,appointment_time=datetime.strptime(slot,"%H:%M").time(),
          source="call_center",status=status,created_by=actor)
    def test_existing_calendar_allowlist_and_quarter_hour(self):
        slots=self.cal.available(self.center.pk,self.day.isoformat())
        self.assertIn("09:00",[s.time for s in slots]);self.assertIn("18:00",[s.time for s in slots])
        self.assertNotIn("18:15",[s.time for s in slots])
        self.appointment()
        self.assertNotIn("10:00",[s.time for s in self.cal.available(self.center.pk,self.day.isoformat())])
        self.assertEqual(self.cal.centers(),((self.center.pk,self.center.name),))
        with self.assertRaises(ValueError):self.cal.available(self.other.pk,self.day.isoformat())
        friday=self.day+timedelta(days=(4-self.day.weekday())%7)
        self.assertEqual(self.cal.available(self.center.pk,friday.isoformat()),())
        self.assertEqual(VisitAppointment.objects.count(),1)
    def test_dry_run_and_idempotency_write_nothing(self):
        for assistant in ("rose","davoodi"):
            s=ActionSession(assistant,self.cal,mode="isolated_rehearsal")
            offer=s.offer(s.lookup(self.center.pk,self.day.isoformat())[0])
            c=SlotConfirmation(s.session_id,offer.offer_id,offer.digest,True,True,True)
            r=s.confirm_dry_run(c)
            self.assertEqual(r.state,"dry_run_available");self.assertFalse(r.countable);self.assertIsNone(r.appointment_id)
            self.assertEqual(s.confirm_dry_run(c),r)
        self.assertEqual(VisitAppointment.objects.count(),0)
        self.assertEqual(PhoneAssistantCallEvent.objects.count(),0)
        self.assertEqual(actual_confirmed_bookings(self.today),{"rose":0,"davoodi":0})
    def test_race_recheck_after_offer(self):
        s=ActionSession("rose",self.cal,mode="isolated_rehearsal")
        offer=s.offer(s.lookup(self.center.pk,self.day.isoformat())[0])
        self.appointment(slot=offer.slot.time)
        c=SlotConfirmation(s.session_id,offer.offer_id,offer.digest,True,True,True)
        self.assertEqual(s.confirm_dry_run(c).state,"slot_conflict")
        self.assertEqual(VisitAppointment.objects.count(),1)
    def test_database_constraint_prevents_concurrent_slot_reservation(self):
        first=self.appointment()
        # Bulk insert bypasses Django validation: actual DB constraint is decisive.
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                VisitAppointment.objects.bulk_create([VisitAppointment(branch=self.center,full_name="other fixture",
                 phone="09120000001",appointment_date=self.day,appointment_time=time(10),source="call_center")])
        self.assertEqual(VisitAppointment.objects.count(),1)
        first.status="cancelled";first.save(update_fields=["status","updated_at"])
        self.assertIn("10:00",[s.time for s in self.cal.available(self.center.pk,self.day.isoformat())])
    def test_real_receipt_counts_only_matching_assistant_and_active_appointment(self):
        rose=User.objects.create(username="lead-voice-rose",is_active=False)
        dav=User.objects.create(username="lead-voice-davoodi",is_active=False)
        p1=PhoneAssistantProspect.objects.create(phone="09120000000",assistant="rose")
        p2=PhoneAssistantProspect.objects.create(phone="09120000001",assistant="davoodi")
        a1=self.appointment("10:00",actor=rose);a2=self.appointment("10:15",actor=dav)
        def event(p,slug,appt):
            return PhoneAssistantCallEvent.objects.create(prospect=p,assistant=slug,occurred_at=timezone.now(),answered=True,appointment=appt,duration_seconds=10)
        e1=event(p1,"rose",a1);e2=event(p2,"davoodi",a2)
        # Mere linked rows are not enough; require matching committed booking audit receipts.
        self.assertEqual(actual_confirmed_bookings(self.today),{"rose":0,"davoodi":0})
        def receipt(e,actor,assistant):
            return AuditLog.objects.create(actor=actor,action="voice_booking",path="/fixture/",method="POST",object_type="voice_request",object_id=str(uuid.uuid4()),
               metadata={"call_id":str(e.call_id),"appointment_id":e.appointment_id,"assistant":assistant,"confirmed":True})
        receipt(e1,rose,"rose");receipt(e2,dav,"davoodi")
        self.assertEqual(actual_confirmed_bookings(self.today),{"rose":1,"davoodi":1})
        receipt(e1,rose,"rose") # duplicate audit must not inflate count
        misleading=event(p2,"davoodi",a1);receipt(misleading,dav,"davoodi") # other owner's appointment cannot be credited
        self.assertEqual(actual_confirmed_bookings(self.today),{"rose":1,"davoodi":1})
        a2.status="cancelled";a2.save(update_fields=["status","updated_at"])
        self.assertEqual(actual_confirmed_bookings(self.today),{"rose":1,"davoodi":0})
