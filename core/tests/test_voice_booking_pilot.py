import hashlib
import json
import os
import uuid
from datetime import timedelta
from unittest.mock import patch
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from core.models import AuditLog, Branch, ReferralLead, VisitAppointment

class VoiceBookingTest(TestCase):
    def setUp(self):
        self.center=Branch.objects.create(name='مجموعه آزمایشی نیاوران',is_active=True)
        self.other=Branch.objects.create(name='مجموعه آزمایشی دیگر',is_active=True)
        self.day=timezone.localdate()+timedelta(days=2)
        if self.day.weekday()==4:self.day+=timedelta(days=1)
        self.token='not-production-example'
        self.env=patch.dict(os.environ,{'VOICE_BOOKING_ENABLED':'1','VOICE_BOOKING_TOKEN_SHA256':hashlib.sha256(self.token.encode()).hexdigest(),'VOICE_BOOKING_BRANCH_IDS':str(self.center.id)})
        self.env.start(); self.addCleanup(self.env.stop)
        self.headers={'HTTP_AUTHORIZATION':'Bearer '+self.token}
    def payload(self,**changes):
        data={'request_id':str(uuid.uuid4()),'confirmed':True,'consent':True,'center':self.center.id,'date':self.day.isoformat(),'time':'10:00','name':'مراجع آزمایشی','phone':'09120000000'}
        data.update(changes);return data
    def book(self,payload):return self.client.post(reverse('voice_book'),json.dumps(payload),content_type='application/json',**self.headers)
    def test_auth_and_disabled(self):
        self.assertEqual(self.client.get(reverse('voice_centers')).status_code,403)
        with patch.dict(os.environ,{'VOICE_BOOKING_ENABLED':'0'}):self.assertEqual(self.book(self.payload()).status_code,403)
        self.assertEqual(VisitAppointment.objects.count(),0)
    def test_centers_allowlist_no_patient_details(self):
        r=self.client.get(reverse('voice_centers'),**self.headers)
        self.assertEqual(r.json()['centers'],[{'id':self.center.id,'name':self.center.name}])
        r=self.client.get(reverse('voice_slots'),{'center':self.other.id,'date':self.day.isoformat()},**self.headers)
        self.assertEqual(r.status_code,400)
    def test_consent_required_and_reject_unapproved_fields(self):
        self.assertEqual(self.book(self.payload(confirmed=False)).status_code,400)
        self.assertEqual(self.book(self.payload(consent=False)).status_code,400)
        self.assertEqual(self.book(self.payload(doctor='x')).status_code,400)
        self.assertFalse(ReferralLead.objects.exists())
    def test_invalid_past_and_center(self):
        self.assertEqual(self.book(self.payload(date=(timezone.localdate()-timedelta(days=1)).isoformat())).status_code,400)
        self.assertEqual(self.book(self.payload(center=self.other.id)).status_code,400)
        self.assertEqual(self.book(self.payload(time='10:05')).status_code,400)
    def test_book_confirmation_retry_and_collision(self):
        payload=self.payload(); r=self.book(payload)
        self.assertEqual(r.status_code,201,r.content)
        self.assertNotIn('phone',r.json()['appointment']);self.assertNotIn('name',r.json()['appointment'])
        self.assertEqual(VisitAppointment.objects.count(),1);self.assertEqual(ReferralLead.objects.count(),1)
        self.assertEqual(AuditLog.objects.filter(action='voice_booking').count(),1)
        self.assertEqual(self.book(payload).status_code,200)
        self.assertEqual(self.book({**payload,'time':'10:15'}).status_code,409)
        self.assertEqual(self.book(self.payload(name='مراجع دوم',phone='09120000001')).status_code,409)
        self.assertEqual(VisitAppointment.objects.count(),1);self.assertEqual(ReferralLead.objects.count(),1)
        r=self.client.get(reverse('voice_slots'),{'center':self.center.id,'date':self.day.isoformat()},**self.headers)
        self.assertNotIn('10:00',r.json()['slots'])
    def test_shared_phone_conflict_does_not_expose_or_overwrite(self):
        self.assertEqual(self.book(self.payload()).status_code,201)
        r=self.book(self.payload(name='دیگر آزمایشی',time='10:15'))
        self.assertEqual(r.status_code,409);self.assertNotIn('مراجع آزمایشی',r.content.decode());self.assertEqual(ReferralLead.objects.count(),1)

