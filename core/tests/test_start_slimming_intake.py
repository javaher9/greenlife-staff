import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from django.contrib.auth.models import User
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from core.lead_ingest_views import _source_profile
from core.models import Attendance, EmployeeProfile, PatientProfile, ReferralLead, StartSlimmingIntake


class StartSlimmingTests(TestCase):
    def post(self, **changes):
        payload = dict(form_id='greenlife-start-slimming-v2', name='Synthetic test', mobile='09121234567',
                       external_id='test-submission-01', branch='niavaran', contact_consent=True,
                       page_url='https://greenlifeclinics.com/?utm_source=instagram', utm_campaign='pilot')
        payload.update(changes)
        with patch.dict('os.environ', {'LEAD_INGEST_TOKEN': 'test-only'}, clear=False):
            return self.client.post('/api/integrations/leads/', json.dumps(payload),
                                    content_type='application/json', HTTP_X_LEAD_TOKEN='test-only')

    def test_rejects_no_consent_and_invalid_branch(self):
        for data in ({'contact_consent': False}, {'contact_consent': 'false'}, {'branch': 'isfahan'},
                     {'external_id': ''}, {'name': ''}, {'mobile': 'invalid'}):
            self.assertEqual(self.post(**data).status_code, 400)
        self.assertFalse(ReferralLead.objects.exists())

    def test_both_branches_attribution_and_retry(self):
        with patch('core.start_slimming.assign_external_lead') as route:
            a = self.post()
            b = self.post(branch='pounak', mobile='09121234568', external_id='test-submission-02')
            retry = self.post(mobile='+989121234567')
        self.assertEqual((a.status_code, b.status_code, retry.status_code), (201, 201, 200))
        self.assertEqual(a.json()['lead_id'], retry.json()['lead_id'])
        self.assertTrue(retry.json()['duplicate'])
        self.assertEqual(route.call_count, 2)
        self.assertEqual(ReferralLead.objects.count(), 2)
        receipt = StartSlimmingIntake.objects.get(lead_id=a.json()['lead_id'])
        self.assertEqual(receipt.branch, 'niavaran')
        self.assertEqual(receipt.attribution['utm_source'], 'instagram')
        self.assertEqual(receipt.attribution['utm_campaign'], 'pilot')
        self.assertTrue(receipt.contact_consent)
        ReferralLead.objects.filter(pk=receipt.lead_id).update(notes='changed')
        receipt.refresh_from_db()
        self.assertEqual(receipt.attribution['campaign_id'], 'start-slimming-tehran')
        self.assertTrue(StartSlimmingIntake.objects.filter(branch='pounak').exists())

    def test_old_lead_and_patient_are_excluded(self):
        old = ReferralLead.objects.create(referrer=_source_profile('website'), phone='09121234567', full_name='Old')
        ReferralLead.objects.filter(pk=old.pk).update(created_at=timezone.now()-timedelta(days=10),
                                                      phone='۰۹۱۲-۱۲۳-۴۵۶۷')
        PatientProfile.objects.create(full_name='Old Patient', phone='09121234568')
        self.assertEqual(self.post().status_code, 409)
        self.assertEqual(self.post(mobile='09121234568').status_code, 409)
        self.assertEqual(ReferralLead.objects.count(), 1)
        self.assertFalse(StartSlimmingIntake.objects.exists())

    def test_id_reuse_with_different_phone_or_branch_rejected(self):
        self.assertEqual(self.post().status_code, 201)
        for changes in ({'mobile':'09121234569'}, {'branch':'pounak'}, {'external_id':'test-submission-99'}):
            r = self.post(**changes)
            self.assertEqual(r.status_code, 409)
            self.assertNotIn('lead_id', r.json())
        self.assertEqual(ReferralLead.objects.count(), 1)

    def test_normal_queue_assigns_present_flower_without_sms(self):
        now = datetime(2026, 12, 22, 12, 30, tzinfo=ZoneInfo('Asia/Tehran'))
        with timezone.override('Asia/Tehran'), patch('django.utils.timezone.now', return_value=now):
            user = User.objects.create_user(username='narges-synthetic-flower')
            flower, _ = EmployeeProfile.objects.update_or_create(
                user=user, defaults={'role':'call_center', 'is_active':True})
            Attendance.objects.update_or_create(user=user, date=now.date(), defaults={'check_in':now})
            with patch('core.sms_event_hooks.schedule_sms_event') as sms:
                result = self.post()
            sms.assert_not_called()
            self.assertEqual(result.status_code, 201)
            self.assertTrue(result.json()['assigned'])
            self.assertEqual(ReferralLead.objects.get(pk=result.json()['lead_id']).assigned_to_id, flower.pk)
