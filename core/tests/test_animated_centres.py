from datetime import datetime, time, timedelta
from types import SimpleNamespace

from django.test import TestCase

from core.animated_centres import TEHRAN, centre_snapshot
from core.device_booking_models import BranchDeviceTypeStatus, DeviceTypeSchedule, PhysicalDevice
from core.finance_reporting import month_edges
from core.models import Branch, VisitAppointment


class AnimatedCentresTests(TestCase):
    def setUp(self):
        self.nia = Branch.objects.create(name='تهران نیاوران')
        self.pon = Branch.objects.create(name='پونک')
        self.now = datetime(2026, 12, 2, 11, 30, tzinfo=TEHRAN)
        self.request = SimpleNamespace(
            user=SimpleNamespace(is_superuser=False, profile=SimpleNamespace(role='admin', branch_id=None)),
        )

    def test_cohort_counts_registration_in_tehran_and_includes_future_visits(self):
        first_day, _ = month_edges(self.now.date())
        boundary = datetime.combine(first_day, time.min, tzinfo=TEHRAN)
        for i, (stamp, status) in enumerate([
            (boundary - timedelta(microseconds=1), 'completed'), (boundary, 'completed'),
            (self.now, 'booked'), (self.now + timedelta(seconds=1), 'completed'),
        ]):
            entry = VisitAppointment.objects.create(
                branch=self.nia, status=status, full_name='fixture', phone='09000000000',
                appointment_date=self.now.date() + timedelta(days=60), appointment_time=time(10, i * 15),
            )
            VisitAppointment.objects.filter(pk=entry.pk).update(created_at=stamp)
        card = centre_snapshot(self.request, self.now)[0]
        self.assertEqual((card['month']['total'], card['month']['completed']), (2, 1))
        self.assertEqual((card['all']['total'], card['all']['completed']), (3, 2))

    def test_inventory_excludes_disabled_branch_types_and_distinguishes_unknown(self):
        equipment = DeviceTypeSchedule.objects.create(code='room-fixture', name='fixture')
        PhysicalDevice.objects.create(branch=self.nia, device_type=equipment, name='unit')
        self.assertEqual(centre_snapshot(self.request, self.now)[0]['devices'], 1)
        BranchDeviceTypeStatus.objects.create(branch=self.nia, device_type=equipment, is_active=False)
        nia, pon, isf = centre_snapshot(self.request, self.now)
        self.assertEqual(nia['devices'], 0)
        self.assertTrue(pon['available'])
        self.assertIsNone(pon['devices'])
        self.assertFalse(isf['available'])

    def test_branch_manager_only_sees_own_centre_and_unassigned_manager_has_no_data(self):
        profile = self.request.user.profile
        profile.role, profile.branch_id = 'manager', self.pon.pk
        self.assertEqual([c['name'] for c in centre_snapshot(self.request, self.now)], ['پونک'])
        profile.branch_id = None
        self.assertEqual(centre_snapshot(self.request, self.now), [])
