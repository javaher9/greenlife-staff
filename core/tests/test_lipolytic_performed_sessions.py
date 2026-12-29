from datetime import time, timedelta
from django.contrib.auth.models import User
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone
from core.models import (AuditLog, Branch, FinancialTransaction, LipolyticPerformedSession,
    PatientLipolyticProgram, PatientProfile, TreatmentCatalogItem, VisitAppointment)
from core.lipolytic_session_views import candidate_toman


@override_settings(PAYROLL_MANAGE_USERNAMES={'internal_manager'},PAYROLL_VIEW_USERNAMES=set(),PAYROLL_OWNER_USERNAMES=set(),PAYROLL_CLINICAL_RATE_POLICY_JSON='[{"effective_from": "2000-01-01", "approved": true, "injection_toman": 2713, "injection_eligible_protocols": ["Synthetic approved protocol"]}]')
class LipolyticSessionTests(TestCase):
    def setUp(self):
        self.branch=Branch.objects.create(name='Synthetic branch')
        self.other_branch=Branch.objects.create(name='Synthetic second branch')
        self.consultant=self.user('consultant',self.branch)
        self.other_consultant=self.user('consultant2',self.branch,'consultant')
        self.performer=self.user('doctor',self.branch)
        self.prescriber=self.user('doctor2',self.branch,'doctor')
        self.other_doctor=self.user('doctor3',self.other_branch,'doctor')
        self.reviewer=self.user('internal_manager',self.branch)
        self.patient=PatientProfile.objects.create(full_name='Synthetic patient',phone='09009999003',home_branch=self.branch)
        self.visit=VisitAppointment.objects.create(branch=self.branch,full_name=self.patient.full_name,
            phone=self.patient.phone,appointment_date=timezone.localdate(),appointment_time=time(10),status='arrived')
        self.program=PatientLipolyticProgram.objects.create(patient=self.patient,appointment=self.visit,
            protocol_name='Synthetic approved protocol',prescribed_by=self.prescriber,sessions_prescribed=2,sessions_completed=1)
        TreatmentCatalogItem.objects.create(category='lipolytic',name='Synthetic approved protocol',branch=self.branch)
        self.url=reverse('patient_lipolytic_sessions',args=[self.patient.pk])
        self.queue=reverse('lipolytic_session_queue')
        self.data={'appointment':self.visit.pk,'program':self.program.pk,'performer':self.performer.pk}

    def user(self,name,branch,role=None):
        u=User.objects.create_user(username=name,password='SyntheticPass')
        u.profile.role=role or name
        u.profile.branch=branch
        u.profile.is_active=True
        u.profile.save()
        return u

    def propose(self, **data):
        self.client.force_login(self.consultant)
        return self.client.post(self.url,{**self.data,**data})

    def act(self,user,action,reason=''):
        self.client.force_login(user)
        return self.client.post(reverse('lipolytic_session_action',args=[LipolyticPerformedSession.objects.get().pk]),
                                {'action':action,'reason':reason})

    def test_end_to_end_and_no_finance_mutation(self):
        before=FinancialTransaction.objects.count()
        self.assertEqual(self.propose().status_code,302)
        row=LipolyticPerformedSession.objects.get()
        self.assertEqual(row.performer,self.performer)
        self.assertEqual(row.recorded_by,self.consultant)
        self.assertEqual(candidate_toman(row),0)
        self.assertEqual(self.propose().status_code,302)
        self.assertEqual(LipolyticPerformedSession.objects.count(),1)
        self.assertEqual(self.act(self.prescriber,'confirm').status_code,403)
        self.assertEqual(self.act(self.consultant,'confirm').status_code,403)
        self.client.force_login(self.performer)
        self.assertContains(self.client.get(self.queue),'تأیید انجام توسط من')
        self.assertNotContains(self.client.get(self.queue),'2,713')
        self.assertEqual(self.act(self.performer,'confirm').status_code,302)
        self.assertEqual(self.act(self.performer,'confirm').status_code,302)
        row.refresh_from_db();self.program.refresh_from_db()
        self.assertEqual(self.program.sessions_completed,2)
        self.assertEqual(self.program.status,'completed')
        self.assertEqual(candidate_toman(row),2713)
        self.assertEqual(row.review_status,'pending')
        self.assertEqual(self.act(self.performer,'approve_pay').status_code,403)
        self.client.force_login(self.reviewer)
        self.assertContains(self.client.get(self.queue),'تأیید نامزد حقوق')
        self.assertEqual(self.act(self.reviewer,'approve_pay').status_code,302)
        row.refresh_from_db()
        self.assertEqual(row.review_status,'approved')
        self.assertEqual(FinancialTransaction.objects.count(),before)
        self.assertEqual(AuditLog.objects.filter(object_type='LipolyticPerformedSession').count(),3)

    def test_reject_reopen_and_approved_cancel_control(self):
        self.propose()
        self.assertEqual(self.act(self.performer,'reject').status_code,400)
        self.assertEqual(self.act(self.performer,'reject','not performed').status_code,302)
        self.assertEqual(self.propose().status_code,400)
        self.assertEqual(self.propose(reason='corrected report').status_code,302)
        self.assertEqual(self.act(self.performer,'confirm').status_code,302)
        self.assertEqual(self.act(self.reviewer,'approve_pay').status_code,302)
        self.assertEqual(self.act(self.reviewer,'cancel','correction').status_code,400)
        self.assertEqual(self.act(self.reviewer,'reset_pay','correction').status_code,302)
        self.assertEqual(self.act(self.reviewer,'cancel','correction').status_code,302)
        self.program.refresh_from_db()
        row=LipolyticPerformedSession.objects.get()
        self.assertEqual(self.program.sessions_completed,1)
        self.assertEqual(candidate_toman(row),0)
        self.assertEqual(self.propose(reason='confirmed correction').status_code,302)
        self.assertEqual(LipolyticPerformedSession.objects.count(),1)

    def test_cross_branch_and_conflicting_duplicate(self):
        self.assertEqual(self.propose(performer=self.other_doctor.pk).status_code,404)
        self.assertEqual(self.propose().status_code,302)
        self.assertEqual(self.propose(performer=self.prescriber.pk).status_code,400)
        self.client.force_login(self.other_consultant)
        self.assertEqual(self.client.post(self.url,self.data).status_code,400)
        self.client.force_login(self.other_doctor)
        self.assertNotContains(self.client.get(self.queue),self.patient.full_name)
        self.assertEqual(self.act(self.other_doctor,'confirm').status_code,403)

    def test_non_actual_and_mismatch(self):
        for status in ('booked','cancelled','no_show'):
            self.visit.status=status;self.visit.save()
            self.assertEqual(self.propose().status_code,400)
        self.visit.status='arrived';self.visit.visit_mode='online';self.visit.save()
        self.assertEqual(self.propose().status_code,400)
        self.visit.visit_mode='in_person';self.visit.save()
        self.visit.appointment_date=timezone.localdate()+timedelta(days=1);self.visit.save()
        self.assertEqual(self.propose().status_code,400)
        self.assertFalse(LipolyticPerformedSession.objects.exists())

    def test_no_unknown_excluded_pay_and_no_backfill(self):
        for protocol in ('Synthetic excluded A','Synthetic excluded B','Synthetic excluded C','Synthetic excluded D','Unknown protocol'):
            with self.subTest(protocol=protocol):
                self.program.protocol_name=protocol;self.program.save()
                # A catalog label must not override explicit exclusions.
                if protocol!='Unknown protocol':
                    TreatmentCatalogItem.objects.create(category='lipolytic',name=protocol,branch=self.branch)
                self.assertEqual(self.propose().status_code,302)
                self.assertEqual(self.act(self.performer,'confirm').status_code,302)
                row=LipolyticPerformedSession.objects.get()
                self.assertEqual(candidate_toman(row),0)
                self.assertEqual(self.act(self.reviewer,'approve_pay').status_code,400)
                self.assertEqual(self.act(self.reviewer,'cancel','test correction').status_code,302)
                row.delete()
        self.assertEqual(self.program.performed_sessions.count(),0)

    def test_csrf_privacy_and_entrypoint(self):
        self.assertEqual(self.client.get(self.url).status_code,302)
        self.client.force_login(self.consultant)
        self.assertContains(self.client.get(self.url),'ثبت انجام جلسه برای تأیید پزشک')
        self.assertRedirects(self.client.get(reverse('lipolytic_sessions_from_visit',args=[self.visit.pk])),
                             self.url+f'?visit={self.visit.pk}')
        csrf=Client(enforce_csrf_checks=True)
        csrf.force_login(self.consultant)
        response=csrf.post(self.url,self.data)
        # Staff global CSRF handler redirects rejected authenticated writes to a safe GET.
        self.assertEqual(response.status_code,302)
        self.assertEqual(response['Cache-Control'],'no-store')
        self.assertFalse(LipolyticPerformedSession.objects.exists())
        self.assertEqual(self.propose(performer='oops').status_code,400)
        other=self.user('consultant-other',self.other_branch,'consultant')
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.assertEqual(self.client.get(reverse('lipolytic_sessions_from_visit',args=[self.visit.pk])).status_code,404)

    def test_stale_appointment_not_payable(self):
        self.propose()
        self.assertEqual(self.act(self.performer,'confirm').status_code,302)
        self.visit.status='cancelled';self.visit.save()
        row=LipolyticPerformedSession.objects.get()
        self.assertEqual(candidate_toman(row),0)
        self.assertEqual(self.act(self.reviewer,'approve_pay').status_code,400)

    def test_staff_actual_entrypoints_and_manager_scope(self):
        self.visit.care_stage='consultant'; self.visit.save()
        self.client.force_login(self.consultant)
        self.assertContains(self.client.get(reverse('consultant_sales_outcomes')+f'?appointment={self.visit.pk}'),
                            reverse('lipolytic_sessions_from_visit',args=[self.visit.pk]))
        self.assertContains(self.client.get(reverse('patient_360',args=[self.patient.pk])),self.url)
        self.client.force_login(self.performer)
        self.assertContains(self.client.get(reverse('doctor_dashboard')),self.queue)
        self.propose()
        self.act(self.performer,'confirm')
        manager=self.user('manager',self.branch)
        outsider=self.user('manager2',self.other_branch,'manager')
        self.client.force_login(manager)
        self.assertEqual(self.client.get(reverse('payroll_dashboard')).status_code,403)
        self.assertContains(self.client.get(self.queue),self.patient.full_name)
        self.assertNotContains(self.client.get(self.queue),'2,713')
        self.assertNotContains(self.client.get(self.queue),'تأیید نامزد حقوق')
        self.assertEqual(self.act(outsider,'approve_pay').status_code,403)
        self.assertEqual(self.act(manager,'approve_pay').status_code,403)
        self.assertEqual(self.act(self.reviewer,'approve_pay').status_code,302)

    def test_payroll_preview_requires_matching_reviewed_injection_and_effective_policy(self):
        from datetime import date
        from decimal import Decimal as D
        from core.models import PayrollSnapshot
        from core.payroll_review_models import PayrollReviewVersion
        from core.payroll_month_preview import preview
        start=date(2026,12,22);end=date(2027,1,21)
        self.visit.appointment_date=start;self.visit.save(update_fields=['appointment_date'])
        self.assertEqual(self.propose().status_code,302)
        self.assertEqual(self.act(self.performer,'confirm').status_code,302)
        self.assertEqual(self.act(self.reviewer,'approve_pay').status_code,302)
        row=LipolyticPerformedSession.objects.get();self.assertEqual(row.candidate_rate_toman,2713)
        employee=PayrollReviewVersion.objects.create(profile=self.performer.profile,effective_month=start,values={'base_mode':'fixed','fixed':'12345','sales_mode':'none','insured':'no'},created_by=self.reviewer)
        historic=PayrollSnapshot.objects.create(profile=self.performer.profile,month_start=date(2026,11,22),net_salary_toman=1234,closed_by=self.reviewer)
        def candidate(raw):
            v=PayrollReviewVersion.objects.create(effective_month=start,values={'injection':raw},created_by=self.reviewer)
            return preview(self.performer.profile,start,end,v,employee)
        self.assertEqual(candidate('2713').amounts['injection'],D(27130))
        for raw in ('2714',''):
            c=candidate(raw);self.assertIsNone(c.amounts['injection']);self.assertTrue(any('تعرفه تزریق جلسه' in x for x in c.blockers))
        for policy in ('','[{"effective_from":"2000-01-01","approved":true,"injection_toman":2714,"injection_eligible_protocols":["Synthetic approved protocol"]}]'):
            with override_settings(PAYROLL_CLINICAL_RATE_POLICY_JSON=policy):
                c=candidate('2713');self.assertIsNone(c.amounts['injection']);self.assertTrue(any('تعرفه تزریق جلسه' in x for x in c.blockers))
        row.refresh_from_db();self.assertEqual(row.candidate_rate_toman,2713);self.assertEqual(row.review_status,'approved')
        historic.refresh_from_db();self.assertEqual(historic.net_salary_toman,1234);self.assertEqual(PayrollSnapshot.objects.filter(profile=self.performer.profile).count(),1)
