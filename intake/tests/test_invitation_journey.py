import base64
import hashlib
from datetime import date, time, timedelta
from unittest.mock import patch
from urllib.parse import urlsplit

import qrcode
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog, BodyAnalysisRecord, Branch, EmployeeProfile, ReferralLead, ReferralProfile, SmsMessageLog, StaffNotification, VisitAppointment
from core.sms import SmsGatewayError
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

    @patch('core.sms.call_api', return_value=(200, {'ids': ['mock-accepted']}))
    @patch('django.utils.timezone.localdate', return_value=date(2026, 11, 30))
    def test_new_booking_to_reception_scan_and_doctor(self, today, gateway):
        self.lead.interested_service = 'خدمات پوستی'
        self.lead.save(update_fields=['interested_service'])
        booked = self.client.post(reverse('call_center_appointment_slot_create', args=[self.lead.pk]), {
            'branch': self.branch.pk, 'appointment_date': today().isoformat(), 'appointment_time': '10:45',
        }, **self.ajax)
        self.assertEqual(booked.status_code, 200, booked.content)
        row = booked.json()['appointment']
        visit = VisitAppointment.objects.get(pk=row['id'])
        self.assertFalse(IntakeInvitation.objects.filter(appointment=visit).exists())
        gateway.assert_not_called()
        self.assertEqual(row['intake_send_url'], reverse('intake_send_link', args=[visit.pk]))
        self.assertEqual(self.client.post(row['intake_send_url'], {}, **self.ajax).json()['status'], 'sent')
        gateway.assert_called_once()
        entry = urlsplit(gateway.call_args.args[1]['body'].split()[-1]).path
        log = SmsMessageLog.objects.get(appointment=visit, purpose='intake_link')
        self.assertEqual(log.provider_ids, ['mock-accepted'])
        self.assertNotIn('/intake/form/', log.body + str(log.response_payload))
        patient = Client()
        questions = patient.get(entry).context['start_url']
        self.assertRedirects(patient.post(questions, {'intake_phone': self.lead.phone}), questions)
        comment = 'توضیح فرضی برای پزشک همین نوبت'
        finished = patient.post(questions, {'reasons': ['خدمات پوستی'], 'conditions': ['دیابت'],
            'comments': comment, 'screening_confirmed': 'on', 'consent': 'on'}, follow=True)
        self.assertContains(finished, 'در زمان نوبت به پذیرش مطب مراجعه کنید')
        self.client.force_login(self.reception)
        desk = self.client.get(reverse('dashboard'))
        self.assertContains(desk, 'فرم اولیه تکمیل شد')
        live_url = reverse('staff_live_status_api')
        state = self.client.get(live_url).json()['intake_rows'][str(visit.pk)]
        self.assertEqual(state['label'], 'فرم اولیه تکمیل شد')
        self.assertFalse(state['can_send'] or state['show_scan'] or state['can_show_qr'])
        self.assertNotContains(desk, comment)
        self.assertNotIn(comment, str(state))
        self.client.post(reverse('receptionist_appointment_status', args=[visit.pk, 'arrived']))
        self.assertTrue(self.client.get(live_url).json()['intake_rows'][str(visit.pk)]['show_scan'])
        self.assertContains(self.client.get(reverse('dashboard')), reverse('scan_station') + f'#scan-{visit.pk}')
        scan = self.client.post(reverse('scan_station'), {
            'appointment_id': visit.pk, 'operator_id': self.reception.profile.pk,
            'weight_kg': '75', 'inbody_score': '80', 'skeletal_muscle_kg': '30',
            'fat_kg': '20', 'whr': '0.8', 'visceral_fat': '8',
        })
        self.assertEqual(scan.status_code, 302)
        self.assertTrue(BodyAnalysisRecord.objects.filter(patient__phone=self.lead.phone).exists())
        doctor = get_user_model().objects.create_user('cycle-doctor')
        EmployeeProfile.objects.update_or_create(user=doctor, defaults={'role': 'doctor', 'branch': self.branch, 'is_active': True})
        self.client.force_login(doctor)
        report = self.client.get(reverse('doctor_dashboard'), {'appointment': visit.pk})
        self.assertContains(report, 'id="doctor-intake"')
        self.assertContains(report, 'دیابت')
        self.assertContains(report, comment)
        self.assertEqual(report.context['selected_appointment'].pk, visit.pk)
        doctor.profile.branch = Branch.objects.create(name='شعبهٔ دیگر پزشک')
        doctor.profile.save(update_fields=['branch'])
        self.assertNotContains(self.client.get(reverse('doctor_dashboard'), {'appointment': visit.pk}), comment)
        gateway.assert_called_once()

    @patch('intake.views.send_sms')
    def test_resend_preserves_links_and_started_form_even_on_failure(self, sms):
        self.client.post(self.send, {}, **self.ajax)
        original = urlsplit(sms.call_args.args[1].split()[-1]).path
        patient = Client()
        questions = patient.get(original).context['start_url']
        self.assertRedirects(patient.post(questions, {'intake_phone': self.lead.phone}), questions)
        invite = IntakeInvitation.objects.get(appointment=self.appointment)
        sent_at, started_at = invite.sent_at, invite.started_at
        sms.side_effect = SmsGatewayError('simulated failure')
        response = self.client.post(self.send, {'resend': '1'}, **self.ajax)
        self.assertEqual(response.status_code, 502)
        invite.refresh_from_db()
        self.assertEqual((invite.sms_status, invite.sent_at, invite.started_at), ('accepted', sent_at, started_at))
        self.assertTemplateUsed(patient.get(questions), 'intake/form.html')
        sms.side_effect = None
        self.assertEqual(self.client.post(self.send, {'resend': '1'}, **self.ajax).json()['status'], 'sent')
        alias = urlsplit(sms.call_args.args[1].split()[-1]).path
        other_phone = Client()
        alias_questions = other_phone.get(alias).context['start_url']
        self.assertTemplateUsed(other_phone.get(alias_questions), 'intake/phone.html')
        answers = {'reasons': ['خدمات پوستی'], 'screening_confirmed': 'on', 'consent': 'on'}
        self.assertTemplateUsed(patient.post(questions, answers, follow=True), 'intake/finished.html')
        self.assertTemplateUsed(other_phone.post(alias_questions, answers), 'intake/finished.html')
        self.assertEqual(StaffNotification.objects.filter(user=self.reception, title='فرم اطلاعات اولیه تکمیل شد').count(), 1)

    @patch('core.sms.call_api')
    def test_desk_qr_belongs_to_arrived_visit_and_never_dispatches(self, gateway):
        qr_page = reverse('intake_reception_qr', args=[self.appointment.pk])
        self.assertEqual(self.client.post(qr_page).status_code, 403)
        self.client.force_login(self.reception)
        self.assertEqual(self.client.post(qr_page).status_code, 404)
        self.appointment.status, self.appointment.appointment_date = 'arrived', timezone.localdate()
        self.appointment.visit_mode = 'online'
        self.appointment.save(update_fields=['status', 'appointment_date', 'visit_mode'])
        self.assertEqual(self.client.post(qr_page).status_code, 404)
        self.appointment.visit_mode = 'in_person'
        self.appointment.save(update_fields=['visit_mode'])
        other = get_user_model().objects.create_user('different-branch-desk')
        EmployeeProfile.objects.update_or_create(user=other, defaults={'role':'receptionist', 'is_active':True,
            'branch':Branch.objects.create(name='شعبهٔ دیگر پذیرش')})
        self.client.force_login(other)
        self.assertEqual(self.client.post(qr_page).status_code, 404)
        self.client.force_login(self.reception)
        self.assertEqual(self.client.get(qr_page).status_code, 302)
        self.assertFalse(IntakeInvitation.objects.filter(appointment=self.appointment).exists())
        with patch('intake.views.qrcode.make', wraps=qrcode.make) as encode:
            result = self.client.post(qr_page, follow=True)
            entry = urlsplit(encode.call_args.args[0]).path
            self.client.get(qr_page)
            self.assertEqual(urlsplit(encode.call_args.args[0]).path, entry)
        self.assertTrue(base64.b64decode(result.context['qr_image']).startswith(b'\x89PNG'))
        self.assertIn('no-store', result['Cache-Control'])
        invite = IntakeInvitation.objects.get(appointment=self.appointment)
        self.assertEqual((invite.sms_status, invite.sent_at, invite.sent_by), ('qr_ready', None, None))
        patient = Client()
        questions = patient.get(entry).context['start_url']
        self.assertContains(patient.post(questions, {'intake_phone': '09120000000'}), 'شماره با نوبت مطابقت ندارد')
        self.assertRedirects(patient.post(questions, {'intake_phone': self.lead.phone}), questions)
        state = self.client.get(reverse('staff_live_status_api')).json()['intake_rows'][str(self.appointment.pk)]
        self.assertEqual(state['label'], 'تکمیل فرم در مطب شروع شده')
        done = patient.post(questions, {'reasons': ['خدمات پوستی'], 'screening_confirmed': 'on', 'consent': 'on'}, follow=True)
        self.assertContains(done, 'برای ادامهٔ پذیرش به منشی مراجعه کنید')
        self.assertRedirects(self.client.post(qr_page), reverse('dashboard') + '#today-appointments', fetch_redirect_response=False)
        gateway.assert_not_called()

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

    @patch('core.sms.call_api', return_value=(200, {'ids':['mock-delivery']}))
    def test_legacy_formatted_phone_normalized_for_sms_and_verification(self,gateway):
        self.appointment.phone='+۹۸ (۹۱۲) ۱۰۰۰۰۸۰'
        self.appointment.save(update_fields=['phone'])
        sent=self.client.post(self.send,{},**self.ajax)
        self.assertEqual(sent.status_code,200)
        self.assertEqual(gateway.call_args.args[1]['number'],'09121000080')
        entry=urlsplit(gateway.call_args.args[1]['body'].split()[-1]).path
        patient=Client()
        questions=patient.get(entry).context['start_url']
        self.assertRedirects(patient.post(questions,{'intake_phone':'09121000080'}),questions)
        self.assertTemplateUsed(patient.get(questions),'intake/form.html')

    @patch('intake.views.send_sms')
    def test_copy_private_link_is_booking_scoped_no_sms_and_no_answer_leak(self,sms):
        url=reverse('intake_copy_link',args=[self.appointment.pk])
        self.assertEqual(self.client.get(url).status_code,405)
        row=self.client.get(self.plaque).json()['operational']['intake_appointments'][0]
        self.assertEqual(row['copy_url'],url)
        prepared=self.client.post(url,{},**self.ajax)
        self.assertEqual(prepared.status_code,200)
        self.assertEqual(prepared.json()['status'],'link_ready')
        invitation=IntakeInvitation.objects.get(appointment=self.appointment)
        self.assertIsNone(invitation.sent_at)
        self.assertIsNone(invitation.completed_at)
        link=urlsplit(prepared.json()['link']).path
        patient=Client()
        questions=patient.get(link).context['start_url']
        self.assertTemplateUsed(patient.get(questions),'intake/phone.html')
        self.assertContains(patient.post(questions,{'intake_phone':'09120000000'}),'شماره با نوبت مطابقت ندارد')
        self.assertRedirects(patient.post(questions,{'intake_phone':self.appointment.phone}),questions)
        comment='نظر خصوصی ساختگی؛ فقط پزشک'
        answers={'reasons':['خدمات پوستی'],'comments':comment,'screening_confirmed':'on','consent':'on'}
        self.assertContains(patient.post(questions,answers,follow=True),'اطلاعات شما ثبت شد')
        patient.post(questions,answers,follow=True)
        notification=StaffNotification.objects.get(user=self.operator,title='فرم اولیه نوبت تکمیل شد')
        self.assertNotIn(comment,notification.message)
        row=self.client.get(self.plaque).json()['operational']['intake_appointments'][0]
        self.assertEqual((row['status'],row['copy_url']),('complete',''))
        self.assertNotIn(comment,str(row))
        self.assertNotIn(link,str(AuditLog.objects.values_list('path','summary','metadata')))
        self.assertEqual(self.client.post(url,{},**self.ajax).json()['status'],'complete')
        sms.assert_not_called()

    @patch('intake.views.send_sms')
    def test_copy_link_preserved_if_sms_fails_and_unauthorized_cannot_copy(self,sms):
        url=reverse('intake_copy_link',args=[self.appointment.pk])
        other=get_user_model().objects.create_user('other-operator-copy')
        EmployeeProfile.objects.update_or_create(user=other,defaults={'role':'call_center','is_active':True,'branch':self.branch})
        self.client.force_login(other)
        self.assertEqual(self.client.post(url).status_code,404)
        self.client.force_login(self.reception)
        self.assertEqual(self.client.post(url).status_code,403)
        self.assertFalse(IntakeInvitation.objects.exists())
        self.client.force_login(self.operator)
        prepared=self.client.post(url,{},**self.ajax)
        link=urlsplit(prepared.json()['link']).path
        sms.side_effect=SmsGatewayError('synthetic error')
        self.assertEqual(self.client.post(self.send,{},**self.ajax).status_code,502)
        invitation=IntakeInvitation.objects.get(appointment=self.appointment)
        self.assertEqual(invitation.sms_status,'link_ready')
        self.assertIsNone(invitation.sent_at)
        self.assertTemplateUsed(Client().get(link),'intake/welcome.html')

    @patch('intake.views.send_sms')
    def test_invalid_multinumber_blocks_both_sends_and_copy(self,sms):
        self.appointment.phone='09121000080 / 09120000000'
        self.appointment.save(update_fields=['phone'])
        for url in (self.send,reverse('intake_copy_link',args=[self.appointment.pk])):
            self.assertEqual(self.client.post(url,{},**self.ajax).status_code,400)
        self.assertFalse(IntakeInvitation.objects.exists())
        sms.assert_not_called()
