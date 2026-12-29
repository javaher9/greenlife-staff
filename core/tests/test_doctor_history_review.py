"""Synthetic regressions for chronology and explicit patient selection."""
from datetime import datetime, time, timedelta
from decimal import Decimal
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from core.models import (
    Branch, BodyAnalysisRecord, FinancialTransaction, PatientCareNote, PatientDietProgram,
    PatientProfile, VisitAppointment,
)

class DoctorHistoryReviewTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name='Synthetic clinic')
        self.other_branch = Branch.objects.create(name='Synthetic other clinic')
        self.doctor = User.objects.create_user(username='synthetic-recheck-doctor')
        profile = self.doctor.profile
        profile.role = 'doctor'
        profile.branch = self.branch
        profile.is_active = True
        profile.save(update_fields=['role','branch','is_active'])
        self.client.force_login(self.doctor)
        self.today = timezone.localdate()
        self.patient = PatientProfile.objects.create(
            full_name='Synthetic migration profile', phone='+989010012345',
            home_branch=self.branch, crm_id='synthetic-crm-identifier',
            farsicom_status='won', medical_history='Synthetic historical medical summary',
        )
        self.old = self.visit(day=self.today-timedelta(days=30), phone='+989010012345', status='completed')
        self.current = self.visit(day=self.today)
        BodyAnalysisRecord.objects.create(patient=self.patient, weight_kg=Decimal('74.0'), recorded_by=self.doctor)
        PatientDietProgram.objects.create(patient=self.patient, appointment=self.old,
            diet_name='Synthetic old nutrition plan', recommendation_pack='Synthetic old recommendation',
            prescribed_by=self.doctor)
        PatientCareNote.objects.create(patient=self.patient, appointment=self.old,
            note_type='clinical', body='Synthetic previous clinical note', author=self.doctor)
        FinancialTransaction.objects.create(source='crm', branch=self.branch, patient_ref=self.patient.crm_id,
            occurred_at=timezone.make_aware(datetime(2026,12,21,12)), amount=Decimal('100000'), entry_type='inc',
            review_status='approved', external_id='synthetic-payment')
        FinancialTransaction.objects.create(source='crm', branch=self.branch, patient_ref=self.patient.crm_id,
            occurred_at=timezone.make_aware(datetime(2026,12,22,12)), amount=Decimal('250000'), entry_type='inc',
            review_status='approved', external_id='synthetic-post-cutover-payment')

    def visit(self, day, phone='09010012345', status='arrived', at=time(10), branch=None, name='Synthetic migration profile'):
        return VisitAppointment.objects.create(branch=branch or self.branch, full_name=name,
            phone=phone, appointment_date=day, appointment_time=at, status=status,
            source='receptionist')

    def test_imported_profile_reuses_identity_and_shows_native_history(self):
        response = self.client.get(reverse('doctor_dashboard'), {'appointment': self.current.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['patient'].pk, self.patient.pk)
        self.assertEqual(PatientProfile.objects.count(), 1)
        self.assertEqual(response.context['selected_visit_number'], 2)
        self.assertContains(response, 'Synthetic previous clinical note')
        self.assertContains(response, 'Synthetic old nutrition plan')
        self.assertContains(response, 'Synthetic historical medical summary')
        self.assertEqual(response.context['analysis_count'], 1)
        # Payment evidence alone is not a clinical encounter; CRM receipts stay in 360.
        response = self.client.get(reverse('patient_360_from_appointment', args=[self.current.pk]), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['patient'].pk, self.patient.pk)
        self.assertEqual(response.context['approved_paid'], Decimal('100000'))
        self.assertContains(response, 'بایگانی CRM')
        self.assertEqual(FinancialTransaction.objects.filter(patient_ref=self.patient.crm_id).count(), 2)
        self.assertContains(response, 'Synthetic old nutrition plan')

    def test_future_bookings_and_no_show_do_not_displace_or_renumber_clinical_history(self):
        self.visit(day=self.today-timedelta(days=10), status='no_show')
        for index in range(1,8):
            self.visit(day=self.today+timedelta(days=index), status='booked')
        response = self.client.get(reverse('doctor_dashboard'), {'appointment':self.current.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['selected_visit_number'], 2)
        self.assertEqual([x['appointment'].pk for x in response.context['patient_visit_rows']], [self.current.pk, self.old.pk])
        self.assertContains(response,'Synthetic previous clinical note')

    def test_invalid_or_other_branch_explicit_selection_never_falls_back_to_another_patient(self):
        other = self.visit(day=self.today, branch=self.other_branch,
            phone='09010099999', name='Synthetic other branch')
        for requested in [other.pk, 999999, 'not-a-visit']:
            response = self.client.get(reverse('doctor_dashboard'), {'appointment':requested})
            self.assertEqual(response.status_code, 200)
            self.assertIsNone(response.context['patient'])
            self.assertIsNone(response.context['selected_appointment'])
        self.assertEqual(PatientProfile.objects.count(), 1)
