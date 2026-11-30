import hashlib
from datetime import time, timedelta
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog, Branch, EmployeeProfile, ReferralLead, ReferralProfile, StaffNotification, VisitAppointment
from intake.models import IntakeInvitation


class InvitationJourneyTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name='شعبه تست دعوت')
        self.operator = get_user_model().objects.create_user('intake-operator')
        self.reception = get_user_model().objects.create_user('intake-reception')
        for user, role in ((self.operator, 'call_center'), (self.reception, 'receptionist')):
            EmployeeProfile.objects.update_or_create(user=user, defaults={'role': role, 'branch': self.branch, 'is_active': True})
        referrer = ReferralProfile.objects.create(user=self.reception, referral_code='INTAKEJOURNEY')
        self.lead = ReferralLead.objects.create(referrer=referrer, full_name='نمونه', phone='09121000080',
                                                assigned_to=self.operator.profile)
        self.appointment = VisitAppointment.objects.create(branch=self.branch, lead=self.lead, full_name='نمونه',
            phone=self.lead.phone, service='خدمات پوستی', appointment_date=timezone.localdate() + timedelta(days=6),
            appointment_time=time(10), status='booked', created_by=self.operator)
        self.client.force_login(self.operator)
        self.plaque = reverse('call_center_call_plaque', args=[self.lead.pk])
        self.send = reverse('intake_send_link', args=[self.appointment.pk])
        self.ajax = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}

    @patch('intake.views.send_sms')
    def test_manual_invite_from_plaque_through_completion(self, sms):
        row = self.client.get(self.plaque).json()['operational']['intake_appointments'][0]
        self.assertEqual((row['send_url'], row['status']), (self.send, 'ready'))
        sms.assert_not_called()
        sent = self.client.post(self.send, {}, **self.ajax)
        self.assertEqual(sent.json()['status'], 'sent')
        self.client.post(self.send, {}, **self.ajax)
        sms.assert_called_once()
        entry = urlsplit(sms.call_args.args[1].split()[-1]).path
        patient = Client()
        welcome = patient.get(entry)
        self.assertTemplateUsed(welcome, 'intake/welcome.html')
        self.assertContains(welcome, 'شروع فرم اطلاعات اولیه')
        self.assertIsNone(self.appointment.intake_invitation.started_at)
        questions = welcome.context['start_url']
        self.assertTemplateUsed(patient.get(questions), 'intake/phone.html')
        self.assertContains(patient.post(questions, {'intake_phone':'09120000000'}), 'شماره با نوبت مطابقت ندارد')
        self.assertTemplateUsed(patient.post(questions, {'consent':'on'}), 'intake/phone.html')
        self.assertRedirects(patient.post(questions, {'intake_phone':'۰۹۱۲۱۰۰۰۰۸۰'}), questions)
        row = self.client.get(self.plaque).json()['operational']['intake_appointments'][0]
        self.assertEqual(row['status'], 'started')
        answers = {'reasons':['خدمات پوستی'], 'comments':'نمونه نگهداری پاسخ', 'screening_confirmed':'on', 'consent':'off'}
        invalid = patient.post(questions, answers)
        self.assertEqual(invalid.context['form']['comments'].value(), answers['comments'])
        self.assertIn('consent', invalid.context['form'].errors)
        self.assertIsNone(IntakeInvitation.objects.get(appointment=self.appointment).completed_at)
        answers['consent'] = 'on'
        completed = patient.post(questions, answers, follow=True)
        self.assertTemplateUsed(completed, 'intake/finished.html')
        self.assertContains(completed, 'اطلاعات شما ثبت شد')
        self.assertContains(completed, 'https://www.youtube.com/@Greenlifeclinic')
        legal_url = reverse('greenlife_legal_team')
        self.assertContains(completed, f'<a href="{legal_url}" rel="noreferrer">تیم حقوقی گرین‌لایف</a>', html=True)
        self.assertNotContains(completed, answers['comments'])
        patient.post(questions, answers)
        self.assertEqual(StaffNotification.objects.filter(user=self.reception, title='فرم اطلاعات اولیه تکمیل شد').count(), 1)
        row = self.client.get(self.plaque).json()['operational']['intake_appointments'][0]
        self.assertEqual((row['status'], row['send_url']), ('complete', ''))
        self.assertGreater(IntakeInvitation.objects.get(appointment=self.appointment).expires_at.date(), self.appointment.appointment_date)
        self.assertIn('no-store', completed['Cache-Control'])

    @patch('intake.views.send_sms')
    def test_reception_can_send_explicitly_after_arrival(self, sms):
        self.client.force_login(self.reception)
        self.appointment.status = 'arrived'
        self.appointment.save(update_fields=['status'])
        self.client.get(reverse('dashboard'))
        sms.assert_not_called()
        response = self.client.post(self.send, {'next': 'dashboard'})
        self.assertRedirects(response, reverse('dashboard'), fetch_redirect_response=False)
        sms.assert_called_once()
        entry = urlsplit(sms.call_args.args[1].split()[-1]).path
        welcome = Client().get(entry)
        self.assertTemplateUsed(welcome, 'intake/welcome.html')
        self.assertTemplateUsed(Client().get(welcome.context['start_url']), 'intake/form.html')

    @patch('intake.views.send_sms')
    def test_invitation_access_and_non_patient_destinations(self, sms):
        self.client.force_login(self.reception)
        self.assertEqual(self.client.post(self.send, {}, **self.ajax).status_code, 404)
        sms.assert_not_called()
        token = 'old-arrived-token-with-valid-hash-for-patient'
        self.appointment.status = 'arrived'
        self.appointment.save(update_fields=['status'])
        invite = IntakeInvitation.objects.create(appointment=self.appointment, token_hash=hashlib.sha256(token.encode()).hexdigest(),
                                                  expires_at=timezone.now()+timedelta(days=1))
        url = reverse('intake_questions', args=[token])
        self.client.post(url, {'comments':'private-test-answer'})
        audit = AuditLog.objects.filter(actor=self.reception, action='write').latest('pk')
        self.assertEqual(audit.metadata['payload'], {})
        self.assertNotIn(token, audit.path + audit.summary)
        invite.expires_at = timezone.now()-timedelta(seconds=5)
        invite.save(update_fields=['expires_at'])
        self.assertContains(self.client.get(url), 'درخواست لینک تازه', status_code=404)
        legal_page = Client().get(reverse('greenlife_legal_team'))
        self.assertContains(legal_page, '<h1>تیم حقوقی گرین‌لایف</h1>', html=True)
        self.assertContains(legal_page, 'tel:02134247')
        self.assertNotContains(legal_page, 'خانم')
        self.assertContains(Client().get(reverse('greenlife_real_estate')), 'بخش املاک')
