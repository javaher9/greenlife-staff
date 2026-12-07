from datetime import datetime, timedelta
from types import SimpleNamespace

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from core.animated_centres import TEHRAN, centre_snapshot
from core.animated_presence import pump_presence
from core.models import Attendance, Branch, EmployeeProfile, FinancialTransaction


class AnimatedPresenceTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 2, 15, 30, tzinfo=TEHRAN)
        self.nia = Branch.objects.create(name='نیاوران')
        self.pon = Branch.objects.create(name='پونک')
        self.viewer = self.staff('reader', 'admin', self.nia)
        self.request = SimpleNamespace(user=self.viewer)

    def staff(self, username, role, branch, surname=''):
        user = User.objects.create_user(username, last_name=surname)
        EmployeeProfile.objects.update_or_create(user=user, defaults={'branch': branch, 'role': role, 'is_active': True})
        user.refresh_from_db()
        return user

    def arrive(self, user, branch, **fields):
        stamp = self.now - timedelta(hours=1)
        return Attendance.objects.create(user=user, branch=branch, date=self.now.date(),
                                         check_in=stamp, **fields)

    def test_pump_reads_only_the_identified_person_and_open_shift(self):
        owner = self.staff('operator', 'quality_control', self.nia, 'نادري')
        self.arrive(self.viewer, self.nia)
        self.assertIs(pump_presence(self.request, self.now), False)
        record = self.arrive(owner, self.nia, status='late')
        self.assertIs(pump_presence(self.request, self.now), True)
        record.check_out = self.now
        record.save()
        self.assertIs(pump_presence(self.request, self.now), False)
        record.check_out = None
        record.date -= timedelta(days=1)
        record.save()
        self.assertIs(pump_presence(self.request, self.now), False)
        self.staff('another', 'doctor', self.pon, 'نادری')
        self.assertIsNone(pump_presence(self.request, self.now))
        with override_settings(ANIMATED_PUMP_OPERATOR_ID=str(owner.pk)):
            self.assertIs(pump_presence(self.request, self.now), False)
            self.viewer.profile.role, self.viewer.profile.branch = 'manager', self.pon
            self.assertIsNone(pump_presence(self.request, self.now))

    def test_each_centre_stays_on_until_its_last_receptionist_leaves(self):
        first = self.staff('desk1', 'receptionist', self.nia)
        cover = self.staff('cover', 'receptionist', self.pon)
        self.arrive(self.staff('dr', 'doctor', self.pon), self.pon)
        a = self.arrive(first, None)  # Legacy records use home branch.
        b = self.arrive(cover, self.nia)
        def desks():
            return {c['name']: c['receptionPresent'] for c in centre_snapshot(self.request, self.now)}
        self.assertEqual(desks(), {'نیاوران': 2, 'پونک': 0, 'اصفهان': None})
        a.check_out = self.now
        a.save()
        self.assertEqual(desks()['نیاوران'], 1)
        b.check_out = self.now
        b.save()
        self.assertEqual(desks()['نیاوران'], 0)

    def test_unusable_attendance_does_not_light_a_centre(self):
        for name, fields in [('leave', {'status': 'leave'}), ('absent', {'status': 'absent'}),
                             ('remote', {'check_in_location_status': 'remote'})]:
            self.arrive(self.staff(name, 'receptionist', self.nia), self.nia, **fields)
        later = self.arrive(self.staff('later', 'receptionist', self.nia), self.nia)
        later.check_in = self.now + timedelta(hours=1)
        later.save()
        self.assertEqual(centre_snapshot(self.request, self.now)[0]['receptionPresent'], 0)

    def test_daily_gauge_excludes_other_branches_periods_and_unapproved_receipts(self):
        for branch, status, delay in [
            (self.nia, 'approved', 0), (self.nia, 'pending', 0), (self.nia, 'approved', -24),
            (self.pon, 'approved', 0), (self.nia, 'approved', 1),
        ]:
            FinancialTransaction.objects.create(branch=branch, entry_type='inc', source='manual',
                review_status=status, amount=25000000, occurred_at=self.now+timedelta(hours=delay))
        self.assertEqual(centre_snapshot(self.request, self.now)[0]['salesToday'], 2.5)
        self.viewer.profile.role = 'manager'
        rows = centre_snapshot(self.request, self.now)
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]['salesToday'])
