from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core.agent_scan import scan_opportunities
from core.management.commands import process_lead_queue as worker
from core.models import AgentOpportunity, AgentScanPulse, EmployeeProfile, ReferralLead, ReferralProfile


class AgentScanTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user = User.objects.create_user('observer-fixture')
        cls.flower, _ = EmployeeProfile.objects.update_or_create(
            user=user, defaults={'role': 'call_center', 'is_active': True})
        cls.referrer = ReferralProfile.objects.create(user=user, referral_code='observer-test')
        cls.lead = ReferralLead.objects.create(
            assigned_to=cls.flower, referrer=cls.referrer, phone='09120000001', full_name='first')
        cls.closed = ReferralLead.objects.create(
            assigned_to=cls.flower, referrer=cls.referrer, phone='09120000002', full_name='won', status='won')

    def test_first_observation_survives_desk_change_without_mutating_lead(self):
        before = list(ReferralLead.objects.order_by('pk').values())
        scan_opportunities()
        self.assertEqual(before, list(ReferralLead.objects.order_by('pk').values()))
        record = AgentOpportunity.objects.get(lead=self.lead)
        self.assertEqual(record.desk, 'first')
        self.assertFalse(AgentOpportunity.objects.filter(lead=self.closed).exists())
        self.assertGreaterEqual(AgentScanPulse.objects.get(pk=1).checked_at, record.detected_at)
        ReferralLead.objects.filter(pk=self.lead.pk).update(next_follow_up=timezone.localdate())
        later = timezone.now() + timedelta(minutes=5)
        with patch('django.utils.timezone.now', return_value=later):
            scan_opportunities()
        self.assertEqual(AgentScanPulse.objects.get(pk=1).checked_at, later)
        self.assertEqual(AgentOpportunity.objects.get(lead=self.lead).detected_at, record.detected_at)
        self.assertEqual(AgentOpportunity.objects.get(lead=self.lead).desk, 'first')

    def test_failed_commit_does_not_advance_pulse_or_leave_partial_results(self):
        old = timezone.now() - timedelta(minutes=15)
        AgentScanPulse.objects.create(pk=1, checked_at=old)
        with patch.object(AgentScanPulse, 'save', side_effect=RuntimeError), self.assertRaises(RuntimeError):
            scan_opportunities()
        self.assertEqual(AgentScanPulse.objects.get(pk=1).checked_at, old)
        self.assertFalse(AgentOpportunity.objects.exists())

    def test_inactive_records_expire_without_recounting_a_continuous_queue(self):
        old = timezone.now() - timedelta(days=61)
        for lead in [self.lead, self.closed]:
            AgentOpportunity.objects.create(lead=lead, desk='first', detected_at=old)
        scan_opportunities()
        self.assertFalse(AgentOpportunity.objects.filter(lead=self.closed).exists())
        self.assertEqual(AgentOpportunity.objects.get(lead=self.lead).detected_at, old)


class AgentScanWorkerTests(SimpleTestCase):
    def test_observer_failure_does_not_stop_distribution(self):
        with patch.object(worker, 'connections') as db, patch(
            'core.agent_scan.scan_opportunities', side_effect=RuntimeError('sensitive detail')
        ), self.assertLogs(worker.logger, level='WARNING') as logs:
            worker._observe_queues()
        db.close_all.assert_called_once_with()
        self.assertNotIn('sensitive detail', str(logs.output))

    def test_thread_startup_failure_still_runs_next_routing_tick(self):
        with patch.object(worker, 'release_pending_leads_if_ready', return_value=0) as route, \
                patch.object(worker, 'close_old_connections'), \
                patch.object(worker, 'Thread', side_effect=RuntimeError) as thread, \
                patch.object(worker.time, 'sleep', side_effect=[None, StopIteration]), \
                self.assertLogs(worker.logger, level='WARNING'), self.assertRaises(StopIteration):
            worker.Command().handle(loop=True, interval=15)
        self.assertEqual(route.call_count, 2)
        thread.assert_called_once()
