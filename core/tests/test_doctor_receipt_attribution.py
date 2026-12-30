from datetime import datetime,time,timedelta
from decimal import Decimal
from django.contrib.auth.models import User
from django.test import TestCase,Client,override_settings
from django.urls import reverse
from django.utils import timezone
from core.crm_income_archive import CRM_INCOME_CUTOVER
from core.models import (AuditLog,Branch,Country,FinancialTransaction,PatientProfile,VisitAppointment,DoctorAttributionDecision)
from core.doctor_receipt_attribution import clinical_doctor,own_patient_candidate,manual_doctor_decision_valid,pending_doctor_decision_valid,annotate_doctor_rows,version

@override_settings(EXECUTIVE_USERNAMES={'doctor-review-admin'})
class DoctorReceiptAttributionTests(TestCase):
    def setUp(self):
        self.country=Country.objects.get_or_create(code='IR',defaults={'name_english':'Iran','name_local':'ایران'})[0]
        self.branch=Branch.objects.create(name='Synthetic Physician Branch',country=self.country)
        self.other_branch=Branch.objects.create(name='Synthetic Other Physician Branch',country=self.country)
        self.admin=User.objects.create_superuser('doctor-review-admin','a@example.invalid','test');self.admin.profile.role='admin';self.admin.profile.save()
        self.consultant=self.user('synthetic-consultant','consultant',self.branch)
        self.other_consultant=self.user('synthetic-other-consultant','consultant',self.other_branch)
        self.doctor=self.user('synthetic-doctor','doctor',self.branch)
        self.other_doctor=self.user('synthetic-doctor-two','doctor',self.branch)
        self.outside_doctor=self.user('synthetic-doctor-outside','doctor',self.other_branch)
        self.flower=self.user('synthetic-flower','call_center',self.branch)
        self.patient=PatientProfile.objects.create(full_name='Synthetic patient',phone='09001111001',crm_id='SYNTH-DOCTOR-CRM')
        self.at=CRM_INCOME_CUTOVER+timedelta(hours=12)
        self.appt=VisitAppointment.objects.create(branch=self.branch,phone=self.patient.phone,
          full_name='Synthetic patient',appointment_date=self.at.date(),appointment_time=time(10),status='arrived',care_stage='consultant',
          doctor_completed_at=self.at-timedelta(hours=1),doctor_completed_by=self.doctor)
        self.client.force_login(self.admin)
        self.consultant_client=Client();self.consultant_client.force_login(self.consultant)

    def user(self,name,role,branch):
        u=User.objects.create_user(name,first_name=name);u.profile.role=role;u.profile.branch=branch;u.profile.country=self.country;u.profile.save();return u

    def receipt(self,**kwargs):
        v=dict(source='manual',entry_type='inc',review_status='approved',branch=self.branch,
               amount=Decimal('10000000'),occurred_at=self.at,patient_ref=self.patient.phone,
               person_name='Synthetic receipt',recorded_by=self.consultant,call_center_owner=self.flower, appointment=self.appt)
        v.update(kwargs);return FinancialTransaction.objects.create(**v)

    def action(self,client,r,doctor,action='propose',own='yes',evidence='Synthetic documented ownership review',v=None):
        d=DoctorAttributionDecision.objects.filter(receipt=r).first()
        return client.post(reverse('doctor_attribution',args=[r.pk]),{'doctor':doctor.pk,'own_patient':own,'evidence':evidence,'action':action,
                         'version':version(r,d) if v is None else v})

    def test_income_column_documented_doctor_and_clinical_conflict_not_ownership(self):
        known=self.receipt()
        conflict=self.receipt(patient_ref='09001111009')
        unknown=self.receipt(appointment=None)
        old=self.receipt(occurred_at=CRM_INCOME_CUTOVER-timedelta(seconds=1))
        page=self.client.get('/finance/',{'date':'1405/10/01','period':'today'})
        self.assertEqual(page.status_code,200);self.assertContains(page,'<th>پزشک</th>',html=True)
        rows={r.pk:r for r in page.context['finance_report']['entries']}
        self.assertEqual(rows[known.pk].doctor_treating.pk,self.doctor.pk)
        self.assertFalse(rows[known.pk].doctor_own_candidate)
        self.assertIsNone(rows[conflict.pk].doctor_treating);self.assertFalse(rows[conflict.pk].doctor_can_edit)
        self.assertIsNone(rows[unknown.pk].doctor_treating);self.assertTrue(rows[unknown.pk].doctor_can_edit)
        self.assertNotIn(old.pk,rows)
        self.assertEqual(page.context['finance_report']['total'],30000000)
        self.assertEqual(DoctorAttributionDecision.objects.count(),0)

    def test_consultant_proposal_admin_approve_idempotent_and_no_finance_mutation(self):
        r=self.receipt(appointment=None);original=list(FinancialTransaction.objects.filter(pk=r.pk).values())[0]
        url=reverse('doctor_attribution',args=[r.pk])
        self.assertContains(self.consultant_client.get(reverse('doctor_attribution_mine')),'Synthetic receipt')
        self.assertEqual(self.consultant_client.get(url).status_code,200)
        prior_version=version(r,None)
        self.assertEqual(self.action(self.consultant_client,r,self.doctor,v=prior_version).status_code,302)
        d=DoctorAttributionDecision.objects.get(receipt=r)
        self.assertEqual(d.status,'pending');self.assertFalse(own_patient_candidate(r,d))
        self.assertEqual(self.action(self.consultant_client,r,self.doctor,v=prior_version).status_code,302)
        self.assertEqual(AuditLog.objects.filter(object_type='DoctorAttributionDecision').count(),1)
        self.assertEqual(self.action(self.consultant_client,r,self.doctor,'approve').status_code,403)
        self.assertEqual(self.action(self.client,r,self.other_doctor,'approve',evidence='Synthetic authorized reassignment').status_code,302)
        d.refresh_from_db();self.assertEqual(d.doctor_id,self.other_doctor.pk);self.assertTrue(own_patient_candidate(r,d))
        self.assertEqual(d.reviewed_by_id,self.admin.pk)
        self.assertEqual(AuditLog.objects.filter(object_type='DoctorAttributionDecision').count(),2)
        self.assertEqual(self.action(self.client,r,self.other_doctor,'approve',evidence='Synthetic authorized reassignment',v=prior_version).status_code,302)
        self.assertEqual(AuditLog.objects.filter(object_type='DoctorAttributionDecision').count(),2)
        self.assertEqual(list(FinancialTransaction.objects.filter(pk=r.pk).values())[0],original)
        self.assertEqual(self.consultant_client.get(url).status_code,403)
        self.assertContains(self.client.get('/finance/',{'date':'1405/10/01'}),'بیمار اختصاصی؛ نامزد بررسی پورسانت')

    def test_branch_role_evidence_and_archive_blocks(self):
        r=self.receipt(appointment=None)
        c=Client();c.force_login(self.other_consultant)
        self.assertEqual(c.get(reverse('doctor_attribution',args=[r.pk])).status_code,403)
        self.assertEqual(self.action(self.consultant_client,r,self.outside_doctor).status_code,400)
        self.assertEqual(self.action(self.consultant_client,r,self.flower).status_code,400)
        archive=self.receipt(source='crm')
        self.assertEqual(self.action(self.client,archive,self.doctor,'approve').status_code,403)
        page=self.client.get('/finance/',{'date':'1405/10/01','ledger':'crm_archive'})
        self.assertEqual(page.status_code,200);self.assertContains(page,'بایگانی CRM · خارج از درآمد و پورسانت')
        old=self.receipt(occurred_at=CRM_INCOME_CUTOVER-timedelta(seconds=1))
        self.assertEqual(self.action(self.client,old,self.doctor,'approve').status_code,403)
        no_patient=self.receipt(appointment=None,patient_ref='')
        self.assertEqual(self.action(self.consultant_client,no_patient,self.doctor).status_code,400)
        self.assertFalse(DoctorAttributionDecision.objects.exists())

    def test_missing_identity_manual_doctor_only_and_later_identity_requires_review(self):
        r=self.receipt(appointment=None,patient_ref='')
        original=list(FinancialTransaction.objects.filter(pk=r.pk).values())[0]
        finance_page=self.client.get('/finance/',{'date':'1405/10/01'})
        self.assertContains(finance_page,'انتخاب دستی پزشک')
        from html.parser import HTMLParser
        class DoctorLinkText(HTMLParser):
            def __init__(self,path):
                super().__init__();self.path=path;self.active=False;self.text=''
            def handle_starttag(self,tag,attrs):
                if (tag=='summary' and dict(attrs).get('title')=='انتخاب دستی پزشک') or (tag=='a' and dict(attrs).get('href')==self.path):self.active=True
            def handle_endtag(self,tag):
                if tag in ('summary','a'):self.active=False
            def handle_data(self,data):
                if self.active:self.text+=data
        parser=DoctorLinkText(reverse('doctor_attribution',args=[r.pk]));parser.feed(finance_page.content.decode())
        self.assertEqual(parser.text.strip(),'نامشخص')
        self.assertContains(self.consultant_client.get(reverse('doctor_attribution_mine')),'انتخاب دستی پزشک')
        url=reverse('doctor_attribution',args=[r.pk])
        self.assertContains(self.consultant_client.get(url),'فقط نام پزشک')
        self.assertEqual(self.action(self.consultant_client,r,self.doctor,own='yes').status_code,400)
        self.assertEqual(self.action(self.client,r,self.doctor,'approve',own='yes').status_code,400)
        self.assertEqual(self.action(self.consultant_client,r,self.doctor,own='no').status_code,302)
        d=DoctorAttributionDecision.objects.get(receipt=r)
        self.assertFalse(own_patient_candidate(r,d));self.assertFalse(manual_doctor_decision_valid(r,d))
        self.assertContains(self.client.get('/finance/',{'date':'1405/10/01'}),'پیشنهاد دستی پزشک')
        self.assertEqual(self.action(self.client,r,self.doctor,'approve',own='no').status_code,302)
        d.refresh_from_db()
        self.assertTrue(manual_doctor_decision_valid(r,d));self.assertFalse(own_patient_candidate(r,d))
        page=self.client.get('/finance/',{'date':'1405/10/01'})
        self.assertContains(page,'هویت بیمار در سند کامل نیست')
        self.assertContains(page,'انتساب دستی پزشک')
        self.assertContains(page,'خارج از پورسانت')
        parser=DoctorLinkText(url);parser.feed(page.content.decode())
        self.assertEqual(parser.text.strip(),self.doctor.get_full_name())
        self.assertEqual(AuditLog.objects.filter(object_type='DoctorAttributionDecision').count(),2)
        self.assertEqual(self.action(self.client,r,self.doctor,'approve',own='no').status_code,302)
        self.assertEqual(AuditLog.objects.filter(object_type='DoctorAttributionDecision').count(),2)
        self.assertEqual(self.action(self.client,r,self.other_doctor,'approve',own='no',evidence='Synthetic corrected physician reference').status_code,302)
        d.refresh_from_db();self.assertEqual(d.doctor_id,self.other_doctor.pk)
        self.assertTrue(manual_doctor_decision_valid(r,d));self.assertFalse(own_patient_candidate(r,d))
        self.assertEqual(AuditLog.objects.filter(object_type='DoctorAttributionDecision').count(),3)
        self.assertTrue(AuditLog.objects.filter(object_type='DoctorAttributionDecision').latest('pk').metadata['identity_missing_manual_only'])
        self.assertEqual(list(FinancialTransaction.objects.filter(pk=r.pk).values())[0],original)
        r.patient_ref=self.patient.phone;r.save(update_fields=['patient_ref'])
        self.assertFalse(manual_doctor_decision_valid(r,d));self.assertFalse(own_patient_candidate(r,d))
        self.assertContains(self.client.get('/finance/',{'date':'1405/10/01'}),'سند تغییر کرده؛ نیازمند تأیید دوباره')

    def test_stale_pending_manual_and_normal_names_not_current_on_ledger(self):
        from django.template.loader import render_to_string
        for changes in ({'patient_ref':self.patient.phone},
                        {'appointment':self.appt,'patient_ref':'09001111009'},
                        {'source':'crm'}):
            r=self.receipt(appointment=None,patient_ref='')
            self.assertEqual(self.action(self.consultant_client,r,self.other_doctor,own='no').status_code,302)
            row=annotate_doctor_rows([r],self.admin)[0]
            self.assertTrue(row.doctor_manual_pending)
            self.assertContains(self.client.get('/finance/',{'date':'1405/10/01'}),'پیشنهاد دستی پزشک')
            for key,value in changes.items():setattr(r,key,value)
            r.save(update_fields=list(changes));r.refresh_from_db()
            row=annotate_doctor_rows([r],self.admin)[0]
            self.assertFalse(row.doctor_manual_pending);self.assertFalse(row.doctor_pending_valid)
            cell=render_to_string('core/_doctor_receipt_cell.html',{'x':row})
            self.assertNotIn(self.other_doctor.get_full_name(),cell)
            self.assertIn('نامشخص',cell)
            self.assertIn('بایگانی CRM' if r.source=='crm' else 'سند تغییر کرده؛ نیازمند تأیید دوباره',cell)
        r=self.receipt(appointment=None)
        self.assertEqual(self.action(self.consultant_client,r,self.other_doctor).status_code,302)
        d=DoctorAttributionDecision.objects.get(receipt=r)
        self.assertTrue(pending_doctor_decision_valid(r,d))
        self.other_doctor.profile.branch=self.other_branch;self.other_doctor.profile.save(update_fields=['branch'])
        row=annotate_doctor_rows([r],self.admin)[0]
        self.assertFalse(row.doctor_pending_valid)
        self.assertNotIn(self.other_doctor.get_full_name(),render_to_string('core/_doctor_receipt_cell.html',{'x':row}))

    def test_manual_only_denies_wrong_scope_conflict_and_csrf(self):
        r=self.receipt(appointment=None,patient_ref='')
        c=Client();c.force_login(self.other_consultant)
        url=reverse('doctor_attribution',args=[r.pk])
        self.assertEqual(c.get(url).status_code,403)
        self.assertEqual(self.action(self.consultant_client,r,self.outside_doctor,own='no').status_code,400)
        self.assertEqual(self.action(self.consultant_client,r,self.doctor,action='approve',own='no').status_code,403)
        self.assertEqual(self.action(self.client,r,self.doctor,'approve',own='no',evidence='').status_code,400)
        conflict=self.receipt(patient_ref='09001111009')
        self.assertEqual(self.action(self.client,conflict,self.doctor,'approve',own='no').status_code,403)
        archive=self.receipt(source='crm',appointment=None,patient_ref='')
        self.assertEqual(self.action(self.client,archive,self.doctor,'approve',own='no').status_code,403)
        browser=Client(enforce_csrf_checks=True);browser.force_login(self.consultant)
        browser.get(url)
        denied=self.action(browser,r,self.doctor,own='no')
        # Staff stale/missing CSRF tokens intentionally recover via a same-path
        # GET redirect; that 302 is NOT approval. Prove no decision/audit write.
        self.assertEqual(denied.status_code,302)
        self.assertEqual(denied['Location'],url)
        self.assertIn('no-store',denied['Cache-Control'])
        self.assertFalse(DoctorAttributionDecision.objects.exists())
        self.assertEqual(AuditLog.objects.filter(object_type='DoctorAttributionDecision').count(),0)
        from django.conf import settings
        csrf=browser.cookies[settings.CSRF_COOKIE_NAME].value
        accepted=browser.post(url,{'doctor':self.doctor.pk,'own_patient':'no',
            'evidence':'Synthetic documented ownership review','action':'propose','version':version(r,None)},HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(accepted.status_code,302)
        self.assertEqual(accepted['Location'],reverse('doctor_attribution_mine'))
        self.assertEqual(DoctorAttributionDecision.objects.get(receipt=r).status,'pending')
        self.assertEqual(AuditLog.objects.filter(object_type='DoctorAttributionDecision').count(),1)

    def test_finance_status_and_receipt_change_invalidates_commission(self):
        r=self.receipt(appointment=None,review_status='pending')
        self.assertEqual(self.action(self.consultant_client,r,self.doctor).status_code,302)
        self.assertEqual(self.action(self.client,r,self.doctor,'approve').status_code,409)
        r.review_status='approved';r.save(update_fields=['review_status'])
        self.assertEqual(self.action(self.client,r,self.doctor,'approve').status_code,302)
        d=DoctorAttributionDecision.objects.get(receipt=r);self.assertTrue(own_patient_candidate(r,d))
        r.amount=Decimal(20000000);r.save(update_fields=['amount'])
        self.assertFalse(own_patient_candidate(r,d))
        self.assertContains(self.client.get('/finance/',{'date':'1405/10/01'}),'سند تغییر کرده؛ نیازمند تأیید دوباره')

    def test_manager_no_own_patient_and_conflicting_clinical_doctor(self):
        r=self.receipt()
        self.assertEqual(self.action(self.client,r,self.other_doctor,'approve',own='no').status_code,302)
        d=DoctorAttributionDecision.objects.get(receipt=r)
        self.assertFalse(own_patient_candidate(r,d));self.assertEqual(clinical_doctor(r)[0].pk,self.doctor.pk)
        page=self.client.get('/finance/',{'date':'1405/10/01'})
        self.assertContains(page,'پزشک ویزیت مستند')
        self.assertContains(page,'غیراختصاصی')
        self.assertContains(page,self.other_doctor.username)

    def test_staff_csrf_and_stale_decision_cannot_overwrite(self):
        r=self.receipt(appointment=None)
        browser=Client(enforce_csrf_checks=True);browser.force_login(self.consultant)
        url=reverse('doctor_attribution',args=[r.pk])
        response=browser.get(url);self.assertEqual(response.status_code,200)
        proposed={'doctor':self.doctor.pk,'own_patient':'yes','evidence':'Synthetic first evidence','action':'propose','version':version(r,None)}
        self.assertIn(browser.post(url,proposed).status_code,(302,403))
        self.assertFalse(DoctorAttributionDecision.objects.filter(receipt=r).exists())
        token=browser.cookies['csrftoken'].value
        self.assertEqual(browser.post(url,proposed,HTTP_X_CSRFTOKEN=token).status_code,302)
        self.assertEqual(browser.post(url,{**proposed,'doctor':self.other_doctor.pk},HTTP_X_CSRFTOKEN=token).status_code,409)
        self.assertEqual(DoctorAttributionDecision.objects.get(receipt=r).doctor_id,self.doctor.pk)
        manager=self.user('synthetic-branch-manager','manager',self.branch)
        c=Client();c.force_login(manager)
        self.assertEqual(c.get(url).status_code,403)

    def test_old_period_clinical_doctor_read_only_and_archive_exclusion(self):
        prior=CRM_INCOME_CUTOVER-timedelta(days=1)
        appt=VisitAppointment.objects.create(branch=self.branch,phone=self.patient.phone,full_name='Historical synthetic',
          appointment_date=prior.date(),appointment_time=time(10),status='completed',care_stage='closed',
          doctor_completed_at=prior-timedelta(hours=1),doctor_completed_by=self.doctor)
        r=self.receipt(appointment=appt,occurred_at=prior)
        page=self.client.get('/finance/',{'date':'1405/09/30','period':'today'})
        item=next(x for x in page.context['finance_report']['entries'] if x.pk==r.pk)
        self.assertEqual(item.doctor_treating.pk,self.doctor.pk)
        self.assertFalse(item.doctor_can_edit);self.assertFalse(item.doctor_own_candidate)
        self.assertEqual(DoctorAttributionDecision.objects.count(),0)

    def test_inline_name_proposal_owner_approval_no_ownership_or_receipt_change(self):
        r=self.receipt(appointment=None)
        original=FinancialTransaction.objects.filter(pk=r.pk).values().get()
        url=reverse('doctor_attribution',args=[r.pk])
        def post(client,doctor,action,decision=None):
            return client.post(url,{'doctor':doctor.pk,'action':action,'inline_name_only':'1',
                'own_patient':'yes','evidence':'forged','version':version(r,decision)})
        self.assertEqual(post(self.consultant_client,self.outside_doctor,'propose').status_code,400)
        self.assertEqual(post(self.consultant_client,self.doctor,'approve').status_code,403)
        self.assertEqual(post(self.consultant_client,self.doctor,'propose').status_code,302)
        d=DoctorAttributionDecision.objects.get(receipt=r)
        self.assertEqual(d.status,'pending');self.assertFalse(d.own_patient)
        self.assertEqual(post(self.client,self.doctor,'approve',d).status_code,302)
        d.refresh_from_db();self.assertEqual(d.status,'approved')
        self.assertEqual(d.proposed_by_id,self.consultant.pk);self.assertFalse(own_patient_candidate(r,d))
        self.assertEqual(FinancialTransaction.objects.filter(pk=r.pk).values().get(),original)
        self.assertEqual(AuditLog.objects.filter(object_type='DoctorAttributionDecision').count(),2)
    def test_inline_does_not_replace_documented_ownership(self):
        r=self.receipt(appointment=None)
        self.assertEqual(self.action(self.consultant_client,r,self.doctor).status_code,302)
        d=DoctorAttributionDecision.objects.get(receipt=r)
        res=self.client.post(reverse('doctor_attribution',args=[r.pk]),{'doctor':self.other_doctor.pk,
            'action':'approve','inline_name_only':'1','version':version(r,d)})
        self.assertEqual(res.status_code,409)
        d.refresh_from_db();self.assertTrue(d.own_patient);self.assertEqual(d.status,'pending')
