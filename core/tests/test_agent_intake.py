from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import DatabaseError
from django.test import TestCase
from django.utils import timezone

from core.agent_campaigns import TAG
from core.agent_intake import capture, valid_phone
from core.call_plaque_models import LeadCallProfile
from core.models import AgentIntake, Attendance, EmployeeProfile, LeadContactPhone, ReferralLead, StaffNotification


class AgentIntakeTests(TestCase):
    now = datetime(2026, 12, 17, 12, 30, tzinfo=ZoneInfo('Asia/Tehran'))
    data = dict(full_name='نمونه', phone='+۹۸۹۱۲۱۲۳۴۵۶۷', interested_service='درخواست تماس')

    def setUp(self):
        zone = timezone.override('Asia/Tehran')
        zone.__enter__()
        self.addCleanup(zone.__exit__, None, None, None)
        clock = patch('django.utils.timezone.now', return_value=self.now)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def run_worker(self):
        # The command normally owns its connection. TestCase instead shares one
        # PostgreSQL transaction across every assertion in this test.
        with patch('core.management.commands.process_lead_queue.close_old_connections'):
            call_command('process_lead_queue')

    def arrive(self):
        user = User.objects.create_user(username='narges-intake')
        flower, _ = EmployeeProfile.objects.update_or_create(
            user=user, defaults={'role': 'call_center', 'is_active': True})
        now = self.clock.return_value
        Attendance.objects.update_or_create(user=user, date=now.date(), defaults={'check_in': now})
        return flower

    def test_arrival_credited_once_across_forms_and_visible_to_owner(self):
        flower = self.arrive()
        with patch('core.sms_event_hooks.schedule_sms_event') as send:
            lead = capture(self.data, 'price', 'هزینه')
            self.assertIsNone(capture(dict(self.data, phone='0912-123-4567'), 'consult', 'مشاوره'))
        send.assert_not_called()
        lead.refresh_from_db()
        self.assertEqual((lead.phone, lead.source_url), ('09121234567', TAG + 'acq-price'))
        self.assertIn('[channel:website]', lead.notes)
        self.assertIn('هزینه', lead.notes)
        self.assertEqual((lead.assigned_to, lead.assigned_at), (flower, self.now))
        self.assertEqual(StaffNotification.objects.filter(user=flower.user, notification_type='call_center_lead').count(), 1)
        receipt = AgentIntake.objects.get()
        self.assertEqual((receipt.lead_id, receipt.agent, receipt.fresh), (lead.pk, 'price', True))
        ReferralLead.objects.filter(pk=lead.pk).update(assigned_to=None, notes='ویرایش')
        self.assertEqual(lead.agent_intake.agent, 'price')
        self.assertEqual(ReferralLead.objects.count(), 1)

    def test_evening_event_released_to_friday_duty_by_normal_worker(self):
        self.clock.return_value = self.now.replace(hour=21)
        link = TAG + 'event-20261218'
        lead = capture(self.data, 'event', 'رویداد', source_url=link)
        self.assertIsNone(lead.assigned_to_id)
        self.assertEqual(lead.source_url, link)
        self.clock.return_value = self.now + timedelta(days=1)
        flower = self.arrive()
        self.run_worker()
        self.run_worker()
        lead.refresh_from_db()
        self.assertEqual(lead.assigned_to, flower)
        self.assertEqual(lead.agent_intake.agent, 'event')
        self.assertEqual(StaffNotification.objects.filter(user=flower.user, notification_type='call_center_lead').count(), 1)

    def test_transient_routing_failure_retains_the_request_for_retry(self):
        flower = self.arrive()
        with patch('core.lead_routing.StaffNotification.objects.create', side_effect=DatabaseError('test')):
            lead = capture(self.data, 'price', 'هزینه')
        self.assertIsNone(lead.assigned_to_id)
        self.assertEqual(lead.agent_intake.agent, 'price')
        self.run_worker()
        lead.refresh_from_db()
        self.assertEqual(lead.assigned_to, flower)

    def test_legacy_contacts_refusals_and_returning_visitors(self):
        first = capture(self.data, 'price', 'هزینه')
        LeadContactPhone.objects.create(lead=first, phone='۰۹۱۲-۱۲۳-۴۵۶۸')
        ReferralLead.objects.filter(pk=first.pk).update(alternate_phone='۰۹۱۲ ۱۲۳ ۴۵۶۹')
        self.assertIsNone(capture(dict(self.data, phone='09121234568'), 'price', 'هزینه'))
        self.clock.return_value = self.now + timedelta(days=2)
        profile = LeadCallProfile.objects.create(lead=first, do_not_contact=True)
        for phone in ('09121234567', '09121234568', '09121234569'):
            self.assertIsNone(capture(dict(self.data, phone=phone), 'price', 'هزینه'))
        profile.do_not_contact = False
        profile.data = {'followup_consent': 'no'}
        profile.save()
        self.assertIsNone(capture(self.data, 'price', 'هزینه'))
        profile.data = {}
        profile.save()
        returned = capture(dict(self.data, phone='09121234568'), 'consult', 'مشاوره')
        self.assertFalse(returned.agent_intake.fresh)
        self.assertEqual(AgentIntake.objects.filter(fresh=True).count(), 1)
        self.assertEqual(ReferralLead.objects.count(), 2)

    def test_invalid_input_never_enters_the_pipeline(self):
        for raw in ('123', '09121234567abc', '12345678901', '', None):
            self.assertEqual(valid_phone(raw), '')
            self.assertIsNone(capture(dict(self.data, phone=raw), 'price', 'هزینه'))
        self.assertEqual(valid_phone('00989121234567'), '09121234567')
        self.assertEqual(valid_phone('+90 532 123 4567'), '+905321234567')
        self.assertIsNone(capture(self.data, 'bad&source=x', 'هزینه'))
        self.assertIsNone(capture(self.data, 'event', 'رویداد', source_url='https://invalid.example/'))
        self.assertFalse(ReferralLead.objects.exists())
