from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.animated_agent_operations import TEHRAN
from core.models import (
    Attendance, Branch, ConsultationPlan, DayaVisitReview, EmployeeProfile, VisitAppointment,
)


class DayaVisitReviewTests(TestCase):
    def setUp(self):
        self.now = timezone.localtime(timezone.now(), TEHRAN).replace(hour=14, minute=30, second=0, microsecond=0)
        self.slot_number = 0
        self.branch = Branch.objects.create(name='نیاوران')
        self.other_branch = Branch.objects.create(name='پونک')
        self.doctor = self.person('test-doctor', 'doctor', self.branch)
        self.consultant = self.person('test-consultant', 'consultant', self.branch)
        self.manager = self.person('test-manager', 'manager', self.branch)
        self.other = self.person('test-other-doctor', 'doctor', self.other_branch)

    def person(self, name, role, branch):
        user = User.objects.create_user(name, first_name=name)
        EmployeeProfile.objects.update_or_create(
            user=user, defaults=dict(branch=branch, role=role, is_active=True),
        )
        return user

    def appointment(self, branch=None, **fields):
        self.slot_number += 1
        appointment_at = self.now - timedelta(minutes=15 * self.slot_number)
        return VisitAppointment.objects.create(
            branch=branch or self.branch, full_name='synthetic-patient-name',
            phone='09120001234', appointment_date=self.now.date(),
            appointment_time=appointment_at.time(),
            status='arrived', **fields,
        )

    def test_doctor_records_once_only_in_authorized_branch_and_without_sale(self):
        appt = self.appointment()
        elsewhere = self.appointment(self.other_branch)
        url = reverse('doctor_action_api')
        self.client.force_login(self.doctor)
        with patch('core.doctor_views.timezone.localdate', return_value=self.now.date()):
            args = dict(action='daya_review', appointment_id=appt.pk, outcome='reviewed')
            self.assertEqual(self.client.post(url, args).status_code, 200)
            self.assertEqual(self.client.post(url, args).status_code, 200)
            self.assertEqual(self.client.post(url, {**args, 'outcome': 'declined'}).status_code, 400)
            self.assertEqual(self.client.post(url, {**args, 'appointment_id': elsewhere.pk}).status_code, 400)
        self.assertEqual(DayaVisitReview.objects.count(), 1)
        appt.refresh_from_db()
        self.assertEqual(appt.daya_review.outcome, 'reviewed')
        self.assertEqual(appt.daya_review.reviewed_by, self.doctor)
        self.assertEqual(appt.care_stage, 'doctor')
        self.assertFalse(appt.financial_transactions.exists())

    def test_nonclinician_and_unarrived_visit_cannot_record_review(self):
        appt = self.appointment()
        VisitAppointment.objects.filter(pk=appt.pk).update(status='booked')
        url = reverse('doctor_action_api')
        args = dict(action='daya_review', appointment_id=appt.pk, outcome='reviewed')
        self.client.force_login(self.manager)
        self.assertEqual(self.client.post(url, args).status_code, 403)
        self.client.force_login(self.doctor)
        with patch('core.doctor_views.timezone.localdate', return_value=self.now.date()):
            self.assertEqual(self.client.post(url, args).status_code, 400)
        self.assertFalse(DayaVisitReview.objects.exists())

    def test_animated_room_shows_scoped_staff_presence_and_review_coverage(self):
        stamp = self.now - timedelta(hours=1)
        for user, branch, shift in (
            (self.doctor, self.branch, {}),
            (self.consultant, self.branch, {'break_started_at': stamp}),
            (self.other, self.other_branch, {}),
        ):
            Attendance.objects.create(user=user, branch=branch, date=self.now.date(), check_in=stamp, **shift)
        reviewed = self.appointment(doctor_completed_at=stamp, doctor_completed_by=self.doctor)
        review = DayaVisitReview.objects.create(appointment=reviewed, outcome='declined', reviewed_by=self.doctor)
        DayaVisitReview.objects.filter(pk=review.pk).update(reviewed_at=stamp)
        pending = self.appointment(doctor_completed_at=stamp, doctor_completed_by=self.doctor)
        self.appointment()  # No completed doctor visit, not part of the denominator.
        self.appointment(self.other_branch, doctor_completed_at=stamp, doctor_completed_by=self.other)
        ConsultationPlan.objects.create(appointment=pending, consultant=self.consultant, finalized_at=stamp)
        self.client.force_login(self.manager)
        with patch('core.animated_agents.timezone.localtime', side_effect=lambda value=None, timezone=None: self.now if value is None else value.astimezone(timezone or TEHRAN)):
            response = self.client.get(reverse('animated_agents'), {'format': 'json'})
        self.assertEqual(response.status_code, 200)
        branches = response.json()['clinic']['branches']
        self.assertEqual([b['id'] for b in branches], [self.branch.pk])
        self.assertEqual(branches[0]['daya'], dict(total=2, recorded=1, pending=1))
        by_name = {row['name']: row for row in branches[0]['staff']}
        self.assertTrue(by_name['test-doctor']['present'])
        self.assertEqual(by_name['test-doctor']['actions'], 2)
        self.assertFalse(by_name['test-consultant']['present'])
        self.assertEqual(by_name['test-consultant']['actions'], 1)
        self.assertNotContains(response, 'synthetic-patient-name')
        self.assertNotContains(response, '09120001234')
        self.assertNotContains(response, 'test-other-doctor')
