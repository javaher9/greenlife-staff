import uuid,os,hashlib
from unittest.mock import patch
from datetime import timedelta,datetime,time
from django.contrib.auth.models import User
from django.db import IntegrityError,transaction
from django.test import TestCase
from django.utils import timezone
from core.models import Branch,VisitAppointment,PhoneAssistantCallEvent,PhoneAssistantProspect,AuditLog,PhoneAssistantKnowledge
from core.voice_booking_rehearsal import StaffCalendarReadOnly,actual_confirmed_bookings,TEHRAN
from deploy.asterisk.rose_advanced.rose_actions import ActionSession,SlotConfirmation,Action,ApprovedReply,ConversationActions,Measurements,MeasurementConfirmation
from deploy.asterisk.rose_advanced.rose_advanced import Rehearsal,BASE,DRAFT
from deploy.asterisk.rose_advanced.rose_knowledge import ReviewedKnowledgeSnapshot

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

    def _conversation(self,assistant="rose",classifier=lambda _:"unknown"):
        class Bank:
            def available(self,k):return k in BASE|DRAFT
        return ConversationActions(Rehearsal(Bank(),classifier,typed_actions=True),
                                   ActionSession(assistant,self.cal,mode="isolated_rehearsal"))

    def test_full_typed_conversation_staff_calendar_entrypoint(self):
        # Import through Django's package namespace, not a second top-level Action
        # enum. This checks the actual typed intent -> real isolated calendar glue.
        for assistant in ("rose","davoodi"):
            g=self._conversation(assistant)
            decision=g.turn("نوبت میخوام",.96)
            self.assertIs(decision.requested_action,Action.SLOTS)
            reply=ApprovedReply(assistant,"زمان‌های آزاد را بررسی می‌کنم. [صرفاً یادداشت مدیر]",True,Action.SLOTS)
            spoken,slots=g.answer(reply,center=self.center.pk,day=self.day.isoformat())
            self.assertNotIn("[",spoken);self.assertTrue(slots)
            offer=g.select_slot(slots[0])
            g.turn("بله",.94)
            self.assertEqual(VisitAppointment.objects.count(),0)
            self.assertEqual(PhoneAssistantCallEvent.objects.count(),0)
            c=SlotConfirmation(g.actions.session_id,offer.offer_id,offer.digest,True,True,True)
            booking=ApprovedReply(assistant,"این زمان را فقط در آزمایش دوباره بررسی می‌کنم.",True,Action.BOOK)
            _,receipt=g.confirm_slot(booking,c)
            self.assertEqual(receipt.state,"dry_run_available");self.assertFalse(receipt.countable)
            self.assertIsNone(receipt.appointment_id);self.assertIn("ثبت یا نگه داشته نشده",receipt.typed_text)
            self.assertEqual(g.confirm_slot(booking,c)[1],receipt)
        self.assertEqual(VisitAppointment.objects.count(),0)
        self.assertEqual(PhoneAssistantCallEvent.objects.count(),0)
        self.assertEqual(actual_confirmed_bookings(self.today),{"rose":0,"davoodi":0})

    def test_typed_adult_bmi_is_not_diagnosis_or_booking(self):
        g=self._conversation()
        d=g.turn("BMI من را حساب کن",.96)
        self.assertIs(d.requested_action,Action.BMI)
        m=Measurements(42,"۱۷۶","۷۵",True)
        c=MeasurementConfirmation(g.actions.session_id,m.digest(),True)
        _,result=g.answer(ApprovedReply("rose","با اطلاعات دقیق تأییدشده بررسی می‌کنم.",True,Action.BMI),
                          measurements=m,measurement_confirmation=c)
        self.assertEqual(result.bmi,"24.2")
        self.assertTrue(result.not_diagnosis)
        self.assertIn("تشخیص",result.typed_text)
        self.assertEqual(VisitAppointment.objects.count(),0)

    def test_actual_approved_knowledge_endpoint_to_current_faq_no_write(self):
        # Entirely synthetic DB and a test-only separate token. The production
        # endpoint has never been authenticated or queried by this rehearsal.
        for scope,status,answer in (
            ("rose","approved","پارکینگ آزمایشی موجود است. [یادداشت مدیر]"),
            ("rose","draft","پاسخ پیش‌نویس نامعتبر"),
            ("rose","archived","پاسخ بایگانی نامعتبر"),
            ("yasaman","approved","پاسخ گل دیگر"),
        ):
            PhoneAssistantKnowledge.objects.create(assistant=scope,status=status,
                question="آیا مجموعه پارکینگ دارد؟",answer=answer)
        PhoneAssistantKnowledge.objects.create(assistant="all",status="approved",
            question="هزینه چقدر است؟",answer="قیمت پس از ارزیابی تعیین می‌شود.")
        token="isolated-knowledge-fixture"
        env={"VOICE_KNOWLEDGE_ENABLED":"1","VOICE_KNOWLEDGE_TOKEN_SHA256":hashlib.sha256(token.encode()).hexdigest()}
        path="/api/private/phone-center/knowledge/"
        with patch.dict(os.environ,env):
            self.assertEqual(self.client.get(path,{"assistant":"rose"}).status_code,403)
            self.assertEqual(self.client.get(path,{"assistant":"rose"},HTTP_AUTHORIZATION="Bearer wrong").status_code,403)
            response=self.client.get(path,{"assistant":"rose"},HTTP_AUTHORIZATION="Bearer "+token)
        self.assertEqual(response.status_code,200)
        payload=response.json()
        self.assertTrue(payload["ok"]);self.assertEqual(len(payload["items"]),2)
        snapshot=ReviewedKnowledgeSnapshot("rose",payload,mode="isolated_rehearsal")
        g=self._conversation()
        g.turn("پارکینگ دارید؟",.96)
        self.assertEqual(g.answer_knowledge(snapshot),("پارکینگ آزمایشی موجود است.",None))
        g.turn("هزینه چنده؟",.96)
        self.assertEqual(g.answer_knowledge(snapshot),("قیمت پس از ارزیابی تعیین می‌شود.",None))
        g.turn("برای دیابت چه دوزی دارو بزنم؟",.97)
        self.assertIsNone(g.answer_knowledge(snapshot))
        self.assertEqual(PhoneAssistantKnowledge.objects.count(),5)
        self.assertEqual(VisitAppointment.objects.count(),0)
        self.assertEqual(PhoneAssistantCallEvent.objects.count(),0)
