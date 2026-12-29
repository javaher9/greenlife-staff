from datetime import date
from django.test import SimpleTestCase
from django.template.loader import get_template
from django.urls import reverse
from .payroll_review_forms import GlobalForm,EmployeeForm

class PayrollReviewTests(SimpleTestCase):
    # All monetary fixtures/account strings below are artificial test values, not operational rates.
    def contract(self, **kw):
        base={'effective_month':'2026-12-22','base_mode':'fixed','fixed':'112233','sales_mode':'none','percent':'',
              'insured':'unknown','payment':'company','shift_minutes':'660','optional_overtime':'off','attendance_deduction':'off','daily_target':'off'}
        base.update(kw)
        return EmployeeForm(base)
    def test_explicit_none_and_amount(self):
        f=self.contract();self.assertTrue(f.is_valid(),f.errors);self.assertEqual(f.serial()['percent'],'')
        self.assertEqual(f.serial()['sales_mode'],'none')
    def test_percent_inheritance_distinct(self):
        f=self.contract(sales_mode='inherit');self.assertTrue(f.is_valid());self.assertEqual(f.serial()['sales_mode'],'inherit')
    def test_missing_specific_percent(self):
        self.assertFalse(self.contract(sales_mode='specific').is_valid())
    def test_non_numeric_percent(self):
        self.assertFalse(self.contract(sales_mode='specific',percent='bad').is_valid())
    def test_percent_limit(self):
        self.assertFalse(self.contract(sales_mode='specific',percent='101').is_valid())
    def test_invalid_month(self):
        self.assertFalse(self.contract(effective_month='2026-12-23').is_valid())
    def test_fixed_requires_value(self):
        self.assertFalse(self.contract(fixed='').is_valid())
    def test_default_draft_deferred_insurance(self):
        f=GlobalForm();self.assertEqual(f.fields['insurance'].initial,'')
        self.assertEqual(f.fields['injection'].initial,'')
        self.assertEqual(f.fields['mission_driver'].initial,'')
    def test_global_valid_and_preserves_blank(self):
        f=GlobalForm({'effective_month':'2026-12-22','injection':'2713','insurance':''})
        self.assertTrue(f.is_valid(),f.errors);self.assertEqual(f.serial()['insurance'],'')
    def test_templates_and_urls(self):
        self.assertTrue(reverse('payroll_review'))
        self.assertTrue(reverse('payroll_review_employee',args=[1]))
        self.assertTrue(get_template('core/payroll_review.html'))
        self.assertTrue(get_template('core/payroll_review_employee.html'))
    def test_iban(self):
        from .payroll_review_forms import normalize_iban,PayrollBankForm
        # Generate a synthetic MOD97-correct account, never a real employee record.
        bban='0000000000000000000000'
        checks=f'{98-(int(bban+"182700")%97):02d}'
        iban='IR'+checks+bban
        self.assertEqual(normalize_iban(iban),iban)
        self.assertEqual(normalize_iban(iban[:-1]+'1'),'')
        self.assertFalse(PayrollBankForm({'iban':iban}).is_valid())
        self.assertTrue(PayrollBankForm({'bank':'mellat','iban':iban,'verified':'on'}).is_valid())

    def test_sarmayeh_txt_exact(self):
        from .payroll_bank_export import bank_payload,BankExportBlocked
        from decimal import Decimal
        source='0000-000-00000000-0'
        target='0000-000-0000000-1'
        txt,rows,total=bank_payload(source,[(target,Decimal('123456'))])
        self.assertEqual(txt,b'N 1 0000-000-00000000-0 123456\r\n0000-000-0000000-1 123456\r\n\r\n')
        self.assertEqual(total,123456)
        for invalid in [[],[(target,Decimal('1.5'))],[(target,1),(target,1)],[('IR000000000000000000000000',1)]]:
            with self.assertRaises(BankExportBlocked):bank_payload(source,invalid)
    def test_missing_private_template_blocks_pair(self):
        from unittest.mock import patch
        from .payroll_bank_export import paired_zip,BankExportBlocked
        with patch.dict('os.environ',{},clear=True):
            with self.assertRaises(BankExportBlocked):paired_zip('0000-000-00000000-0',[('0000-000-0000000-1',1)],'1405-10')
    def test_bank_form_separates_account_and_sheba(self):
        from .payroll_review_forms import PayrollBankForm
        self.assertFalse(PayrollBankForm({'bank':'sarmayeh','verified':'on','direct_account':'123'}).is_valid())
        self.assertTrue(PayrollBankForm({'bank':'sarmayeh','verified':'on','direct_account':'0000-000-0000000-1'}).is_valid())
    def test_scheduled_and_optional(self):
        from .payroll_month_preview import attendance_minutes
        self.assertEqual(attendance_minutes(720,660,480,False),(180,0))
        self.assertEqual(attendance_minutes(720,660,480,True),(180,60))
        self.assertEqual(attendance_minutes(460,660,480,True),(0,0))
    def test_unknowns_distinct_and_known_subtotal(self):
        from .payroll_month_preview import Candidate
        c=Candidate();c.add('base',1000,'contract');c.add('sales',10000,'receipt');c.add('sales_commission',50,'receipt')
        c.add('refund_deduction',-10,'return');c.issue('unverified')
        self.assertEqual(c.finish().amounts['net_known'],1040)
        self.assertIsNone(c.amounts['insurance'])
        self.assertIsNone(c.amounts['mission'])
        self.assertEqual(len(c.blockers),1)
    def test_review_form_validation(self):
        from .payroll_review_forms import PayrollEvidenceForm
        sample={'event_date':'2026-12-22','kind':'mission','source_ref':'synthetic-1','decision':'approved','value':'driver','note':'synthetic','attested':'on'}
        self.assertTrue(PayrollEvidenceForm(sample).is_valid())
        self.assertFalse(PayrollEvidenceForm({**sample,'value':'maybe'}).is_valid())
        self.assertFalse(PayrollEvidenceForm({**sample,'kind':'return','value':'-300'}).is_valid())

from django.test import TestCase
class PayrollActualPreviewTests(TestCase):
    def test_confirmed_cc_income_and_attested_return_mission(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from django.contrib.auth import get_user_model
        from core.models import EmployeeProfile, FinancialTransaction, Branch
        from .payroll_review_models import PayrollReviewVersion,PayrollEvidenceReview
        from .payroll_month_preview import preview
        from decimal import Decimal as D
        U=get_user_model()
        reviewer=U.objects.create(username='synthetic-reviewer')
        user=U.objects.create(username='synthetic-cc')
        p,_=EmployeeProfile.objects.get_or_create(user=user)
        p.role='call_center';p.save()
        b=Branch.objects.create(name='Synthetic branch')
        p.branch=b;p.save()
        start=date(2026,12,22);end=date(2027,1,21)
        ts=datetime(2026,12,22,10,tzinfo=ZoneInfo('Asia/Tehran'))
        for source,review,amount in [('manual','approved',1000000),('crm','approved',54719),('manual','pending',9000000)]:
            FinancialTransaction.objects.create(branch=b,call_center_owner=user,occurred_at=ts,source=source,entry_type='inc',review_status=review,amount=amount)
        cfg=PayrollReviewVersion.objects.create(effective_month=start,values={'cc_sales':'2.3','cc_refund':'3.7','mission_driver':'731'},created_by=reviewer)
        person=PayrollReviewVersion.objects.create(profile=p,effective_month=start,values={'base_mode':'fixed','fixed':'12345','sales_mode':'inherit','insured':'no'},created_by=reviewer)
        for k,v in [('return','10000'),('mission','driver')]:
            PayrollEvidenceReview.objects.create(profile=p,event_date=start,kind=k,value=v,decision='approved',source_ref='synthetic-'+k,note='synthetic',reviewed_by=reviewer)
        c=preview(p,start,end,cfg,person)
        self.assertEqual(c.amounts['base'],D(123450));self.assertEqual(c.amounts['sales'],D(1000000))
        self.assertEqual(c.amounts['sales_commission'],D(23000));self.assertEqual(c.amounts['refund_deduction'],-D(3700));self.assertEqual(c.amounts['mission'],D(7310))
        self.assertTrue(c.blockers);self.assertIsNone(c.amounts['injection'])

class PayrollChartTests(SimpleTestCase):
    def test_missing_month_splits_segments(self):
        from types import SimpleNamespace
        from .payroll_review_charts import chart_data
        chart=chart_data([{'label':'first','snap':SimpleNamespace(net_salary_toman=12)},{'label':'missing','snap':None},{'label':'last','snap':SimpleNamespace(net_salary_toman=24)}])[0]
        self.assertEqual(len(chart['segments']),2)
        self.assertEqual(len(chart['points']),2)
        self.assertFalse(chart['unknown'])

class PayrollMissionReviewTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        from core.models import EmployeeProfile,Branch,LeaveRequest
        from django.utils import timezone
        from .payroll_review_models import PayrollMissionDay
        U=get_user_model()
        a=Branch.objects.create(name='Synthetic A');b=Branch.objects.create(name='Synthetic B')
        self.day=date(2026,12,22)
        def person(name,role,branch):
            u=U.objects.create(username=name)
            p,_=EmployeeProfile.objects.get_or_create(user=u)
            p.role=role;p.branch=branch;p.save()
            return u,p
        self.staff,self.profile=person('synthetic-staff','employee',a)
        self.manager,self.manager_profile=person('synthetic-manager','manager',a)
        self.other,self.other_profile=person('synthetic-other','manager',b)
        self.plan=LeaveRequest.objects.create(user=self.staff,request_type='mission',start_date=self.day,end_date=self.day,status='approved',reviewed_by=self.manager)
        self.row=PayrollMissionDay.objects.create(profile=self.profile,request=self.plan,branch=a,day=self.day,driving=True,destination='Synthetic',completion_note='Synthetic')
    def test_manager_scope_and_no_self_approval(self):
        from .payroll_mission_views import can_review_mission,valid_mission_day
        self.assertTrue(can_review_mission(self.manager,self.manager_profile,self.row))
        self.assertFalse(can_review_mission(self.other,self.other_profile,self.row))
        self.assertFalse(can_review_mission(self.staff,self.profile,self.row))
        self.assertFalse(valid_mission_day(self.row))
    def test_approval_and_mission_rate_once(self):
        from django.utils import timezone
        from .payroll_review_models import PayrollReviewVersion,PayrollEvidenceReview
        from .payroll_month_preview import preview
        from .payroll_mission_views import valid_mission_day
        from decimal import Decimal
        self.row.status='approved';self.row.reviewed_by=self.manager;self.row.reviewed_at=timezone.now();self.row.save()
        self.assertTrue(valid_mission_day(self.row))
        cfg=PayrollReviewVersion.objects.create(effective_month=self.day,values={'mission_driver':'731'},created_by=self.manager)
        PayrollEvidenceReview.objects.create(profile=self.profile,event_date=self.day,kind='mission',source_ref='duplicate-synthetic',decision='approved',value='driver',note='duplicate',reviewed_by=self.manager)
        c=preview(self.profile,self.day,date(2027,1,21),cfg,None)
        self.assertEqual(c.amounts['mission'],Decimal('7310'))
        self.assertTrue(any('تکراری' in b for b in c.blockers))
        self.plan.status='rejected';self.plan.save()
        self.row.refresh_from_db();self.assertFalse(valid_mission_day(self.row))
    def test_claimant_and_other_branch_cannot_review(self):
        from django.urls import reverse
        url=reverse('payroll_mission_review',args=[self.row.pk])
        for user in (self.staff,self.other):
            self.client.force_login(user)
            result=self.client.post(url,{'decision':'approved','note':'synthetic'})
            self.assertEqual(result.status_code,403)
        self.row.refresh_from_db();self.assertEqual(self.row.status,'pending')
    def test_branch_manager_review_post(self):
        from django.urls import reverse
        self.client.force_login(self.manager)
        result=self.client.post(reverse('payroll_mission_review',args=[self.row.pk]),{'decision':'approved','note':'synthetic checked'})
        self.assertEqual(result.status_code,302)
        self.row.refresh_from_db();self.assertEqual(self.row.status,'approved')
    def test_staff_cannot_view_any_payroll(self):
        from django.urls import reverse
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse('payroll_review')).status_code,403)
        self.assertEqual(self.client.get(reverse('payroll_review_employee',args=[self.profile.pk])).status_code,403)
        self.assertEqual(self.client.get(reverse('payroll_mission_workspace')).status_code,200)
    def test_payroll_route_light_for_default_theme_only_on_payroll(self):
        from django.test import override_settings
        from django.urls import reverse
        self.manager.profile.preferred_theme='default';self.manager.profile.save(update_fields=['preferred_theme'])
        self.client.force_login(self.manager)
        with override_settings(PAYROLL_MANAGE_USERNAMES={self.manager.username}):
            for name,args in [('payroll_review',[]),('payroll_review_employee',[self.profile.pk]),('payroll_dashboard',[])]:
                r=self.client.get(reverse(name,args=args)+'?jy=1405&jm=10')
                self.assertContains(r,'id="gl-account-light"')
                self.assertContains(r,'core/account-light.css?v=2')
            unrelated=self.client.get(reverse('profile'))
            self.assertNotContains(unrelated,'id="gl-account-light"')
            self.assertNotContains(unrelated,'core/account-light.css?v=2')
            self.manager.profile.refresh_from_db()
            self.assertEqual(self.manager.profile.preferred_theme,'default')

    def test_owner_review_pages_render(self):
        from django.urls import reverse
        from django.test import override_settings
        with override_settings(PAYROLL_OWNER_USERNAMES={self.manager.username}):
            self.client.force_login(self.manager)
            result=self.client.get(reverse('payroll_review')+'?jy=1405&jm=10')
            self.assertEqual(result.status_code,200)
            result=self.client.get(reverse('payroll_review_employee',args=[self.profile.pk])+'?jy=1405&jm=10')
            self.assertEqual(result.status_code,200)
            # A signed bank archive is not emitted on GET.
            self.assertEqual(self.client.get(reverse('payroll_review_export',args=['bank'])+'?jy=1405&jm=10').status_code,405)
    def test_bank_export_requires_explicit_separate_permission_and_csrf(self):
        from django.test import override_settings,Client
        from django.urls import reverse
        from unittest.mock import patch
        self.manager.is_superuser=True;self.manager.save(update_fields=['is_superuser'])
        self.client.force_login(self.manager)
        url=reverse('payroll_review_export',args=['bank'])+'?jy=1405&jm=10'
        page=reverse('payroll_review')+'?jy=1405&jm=10'
        # Neither the management nor the owner grant nor superuser bypasses the separate bank grant.
        with override_settings(PAYROLL_OWNER_USERNAMES={self.manager.username},PAYROLL_MANAGE_USERNAMES={self.manager.username},PAYROLL_BANK_EXPORT_USERNAMES=set()),patch('core.payroll_bank_export.paired_zip') as paired:
            self.assertEqual(self.client.post(url).status_code,403)
            r=self.client.get(page);self.assertEqual(r.status_code,200)
            self.assertNotContains(r,'بانک سرمایه (TXT+PDF)')
            self.assertContains(r,'Excel فیش‌های قطعی')
            self.assertContains(r,'PDF فیش‌های قطعی')
            paired.assert_not_called()
        with override_settings(PAYROLL_OWNER_USERNAMES=set(),PAYROLL_MANAGE_USERNAMES={self.manager.username},PAYROLL_BANK_EXPORT_USERNAMES={self.other.username}):
            self.assertEqual(self.client.post(url).status_code,403)
        with override_settings(PAYROLL_OWNER_USERNAMES=set(),PAYROLL_MANAGE_USERNAMES={self.manager.username},PAYROLL_BANK_EXPORT_USERNAMES={self.manager.username}),patch('core.payroll_bank_export.paired_zip') as paired:
            self.assertEqual(self.client.get(url).status_code,405)
            self.assertEqual(self.client.post(url).status_code,409) # no confirmed closed snapshots
            self.assertNotContains(self.client.get(page),'بانک سرمایه (TXT+PDF)')
            protected=Client(enforce_csrf_checks=True);protected.force_login(self.manager)
            # Project CSRF_FAILURE_VIEW redirects authenticated staff to a safe GET.
            rejected=protected.post(url,HTTP_REFERER=page)
            self.assertEqual(rejected.status_code,302)
            self.assertEqual(rejected['Location'],page)
            self.assertNotEqual(rejected.get('Content-Type'),'application/zip')
            protected.get(page)
            token=protected.cookies['csrftoken'].value
            self.assertEqual(protected.post(url,HTTP_X_CSRFTOKEN=token).status_code,409)
            paired.assert_not_called()

    def test_bank_export_unverified_closed_snapshot_blocks_even_allowlisted(self):
        from django.test import override_settings
        from django.urls import reverse
        from core.models import PayrollSnapshot
        from unittest.mock import patch
        PayrollSnapshot.objects.create(profile=self.profile,month_start=self.day,net_salary_toman=1234,closed_by=None)
        self.client.force_login(self.manager)
        with override_settings(PAYROLL_MANAGE_USERNAMES={self.manager.username},PAYROLL_BANK_EXPORT_USERNAMES={self.manager.username}),patch('core.payroll_bank_export.paired_zip') as paired:
            self.assertEqual(self.client.post(reverse('payroll_review_export',args=['bank'])+'?jy=1405&jm=10').status_code,409)
            paired.assert_not_called()

    def test_legacy_finalize_and_reopen_require_separate_grant(self):
        from django.test import override_settings
        from django.urls import reverse
        from core.models import PayrollSnapshot
        month=date(2026,11,22)
        saved=PayrollSnapshot.objects.create(profile=self.profile,month_start=month,net_salary_toman=1234,closed_by=self.manager)
        self.manager.is_superuser=True;self.manager.save(update_fields=['is_superuser'])
        self.client.force_login(self.manager)
        url=reverse('payroll_dashboard')
        with override_settings(PAYROLL_OWNER_USERNAMES={self.manager.username},PAYROLL_MANAGE_USERNAMES={self.manager.username},PAYROLL_FINALIZE_USERNAMES=set()):
            self.assertEqual(self.client.post(url,{'action':'close_month','jy':1405,'jm':9}).status_code,403)
            self.assertEqual(self.client.post(url,{'action':'reopen_month','jy':1405,'jm':9}).status_code,403)
            self.assertTrue(PayrollSnapshot.objects.filter(pk=saved.pk).exists())
            r=self.client.get(url,{'jy':1405,'jm':9})
            self.assertNotContains(r,'name="action" value="close_month"')
            self.assertNotContains(r,'name="action" value="reopen_month"')
        with override_settings(PAYROLL_MANAGE_USERNAMES={self.manager.username},PAYROLL_FINALIZE_USERNAMES={self.manager.username}):
            # Even separately authorized legacy finalizers cannot close Dey and later.
            self.assertEqual(self.client.post(url,{'action':'close_month','jy':1405,'jm':10}).status_code,302)
            self.assertFalse(PayrollSnapshot.objects.filter(month_start=self.day).exists())

    def test_impersonation_denies_payroll(self):
        from django.urls import reverse
        from django.test import override_settings
        with override_settings(PAYROLL_OWNER_USERNAMES={self.manager.username}):
            self.client.force_login(self.manager)
            session=self.client.session;session['impersonator_user_id']=self.other.pk;session.save()
            self.assertEqual(self.client.get(reverse('payroll_review')).status_code,403)
    def test_attendance_evidence_bound_suggestion_manual_auto_and_stale(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from django.utils import timezone
        from core.models import Attendance,AttendanceCorrectionRequest
        from .payroll_review_models import PayrollEvidenceReview
        from .payroll_attendance_review import attendance_evidence,attendance_review_rows
        from decimal import Decimal
        from .payroll_month_preview import current_facts
        begin=datetime(2026,12,22,9,tzinfo=ZoneInfo('Asia/Tehran'))
        finish=datetime(2026,12,22,16,tzinfo=ZoneInfo('Asia/Tehran'))
        att=Attendance.objects.create(user=self.staff,branch=self.profile.branch,date=self.day,check_in=begin,check_out=finish)
        req=AttendanceCorrectionRequest.objects.create(user=self.staff,attendance=att,date=self.day,requested_check_in=begin,requested_check_out=finish,
             status='approved',reviewed_by=self.manager,reviewed_at=timezone.now(),reason='synthetic correction')
        actual,ref,error=attendance_evidence(att)
        self.assertEqual(actual,420);self.assertTrue(ref)
        def evidence(kind,value,source):
            return PayrollEvidenceReview.objects.create(profile=self.profile,event_date=self.day,kind=kind,value=value,
                source_ref=source,decision='approved',reviewed_by=self.manager,note='synthetic')
        evidence('workday','regular','synthetic calendar')
        evidence('attendance_minutes','60',ref)
        cfg={'base_hours':'8','attendance_hourly':'1000'}
        person={'shift_minutes':'660','attendance_deduction':'off'}
        end=date(2027,1,21)
        def proposals(p=person):
            return attendance_review_rows(self.profile,self.day,end,cfg,p,current_facts(self.profile,self.day,end))[0]
        self.assertEqual(proposals()['shortfall_minutes'],60)
        self.assertEqual(proposals()['suggestion_rial'],Decimal('10000'))
        self.assertIsNone(proposals()['apply_rial'])
        self.assertEqual(proposals({**person,'attendance_deduction':'on'})['apply_rial'],-Decimal('10000'))
        evidence('attendance','500',ref)
        self.assertEqual(proposals()['apply_rial'],-Decimal('5000'))
        att.break_total_minutes=1;att.save()
        self.assertIsNone(proposals()['apply_rial'])
    def test_missing_checkout_never_deducted(self):
        from core.models import Attendance
        from .payroll_attendance_review import attendance_evidence
        a=Attendance.objects.create(user=self.staff,branch=self.profile.branch,date=self.day)
        self.assertEqual(attendance_evidence(a)[0],None)
    def test_confirmed_family_rates_requires_valid_rial_amounts(self):
        from .payroll_review_forms import GlobalForm
        invalid=GlobalForm({'effective_month':'2026-12-22','family_rates_confirmed':'on','marriage':'','child':'1.234'})
        self.assertFalse(invalid.is_valid())
        valid=GlobalForm({'effective_month':'2026-12-22','family_rates_confirmed':'on','marriage':'2713','child':'981.7'})
        self.assertTrue(valid.is_valid(),valid.errors)
    def test_material_count_summary(self):
        from .payroll_month_preview import Candidate
        from decimal import Decimal
        c=Candidate()
        for i in range(2):
            c.add('meso_rx',8719,str(i));c.lines[-1]['material']='synthetic-material'
        c.finish()
        self.assertEqual(c.meso_summary[0]['count'],2)
        self.assertEqual(c.meso_summary[0]['subtotal_rial'],Decimal('17438'))
    def test_release_has_no_operational_defaults(self):
        from .payroll_review_forms import GlobalForm,GROUPS,MATERIAL_SLOTS
        f=GlobalForm()
        for _,fields in GROUPS:
            for name,_,_,_ in fields:self.assertEqual(f.fields[name].initial,'',name)
        self.assertEqual(MATERIAL_SLOTS[0],'material_1')
        self.assertEqual(MATERIAL_SLOTS[-1],'material_8')

class PayrollPersonalDailyTargetTests(TestCase):
    """The personal switch, not a generic role setting, authorizes both signs."""
    def setUp(self):
        from django.contrib.auth import get_user_model
        from core.models import EmployeeProfile,Branch,PayrollSnapshot
        U=get_user_model()
        self.reviewer=U.objects.create(username='synthetic-target-reviewer')
        self.user=U.objects.create(username='synthetic-target-employee')
        self.profile,_=EmployeeProfile.objects.get_or_create(user=self.user)
        self.profile.role='call_center'
        self.profile.branch=Branch.objects.create(name='Synthetic target branch')
        self.profile.save()
        self.start=date(2026,12,22);self.end=date(2027,1,21)
        self.snapshot=PayrollSnapshot.objects.create(profile=self.profile,month_start=date(2026,11,22),net_salary_toman=1234,closed_by=self.reviewer)
        self.cfg={'target_cc_penalty_enabled':'no'}
        for prefix in ('target_cc_','target_consultant_'):
            self.cfg.update({prefix+key:value for key,value in [('zero','17'),('red','11'),('blue','13'),('endblue','19')]})

    def candidate(self,role='call_center',enabled='on',changes=None):
        from datetime import timedelta
        from .payroll_month_preview import preview
        from .payroll_review_models import PayrollEvidenceReview,PayrollReviewVersion
        from core.models import PayrollSnapshot
        self.profile.role=role;self.profile.save(update_fields=['role'])
        for offset,color in enumerate(('zero','red','normal','blue','endblue')):
            PayrollEvidenceReview.objects.create(profile=self.profile,event_date=self.start+timedelta(days=offset),kind='target',value=color,decision='approved',source_ref='synthetic-target-'+color,note='synthetic',reviewed_by=self.reviewer)
        config=dict(self.cfg);config.update(changes or {})
        global_version=PayrollReviewVersion.objects.create(effective_month=self.start,values=config,created_by=self.reviewer)
        employee_version=PayrollReviewVersion.objects.create(profile=self.profile,effective_month=self.start,values={'base_mode':'fixed','fixed':'12345','sales_mode':'none','insured':'no','daily_target':enabled},created_by=self.reviewer)
        c=preview(self.profile,self.start,self.end,global_version,employee_version)
        self.snapshot.refresh_from_db()
        self.assertEqual(self.snapshot.net_salary_toman,1234)
        self.assertEqual(PayrollSnapshot.objects.filter(profile=self.profile).count(),1)
        return c

    def test_cc_on_overrides_general_no_all_four_colors(self):
        c=self.candidate();self.assertEqual(c.amounts['target'],40)
        self.assertEqual(sorted(line['rial'] for line in c.lines if line['component']=='target'),[-170,-110,130,190])

    def test_cc_off_never_applies_any_color(self):
        c=self.candidate(enabled='off',changes={'target_cc_penalty_enabled':'yes'})
        self.assertIsNone(c.amounts['target']);self.assertFalse(any(line['component']=='target' for line in c.lines))

    def test_consultant_on_applies_both_signs(self):
        c=self.candidate(role='consultant');self.assertEqual(c.amounts['target'],40)
        self.assertEqual(sorted(line['rial'] for line in c.lines if line['component']=='target'),[-170,-110,130,190])

    def test_missing_one_rate_blocks_whole_target_policy(self):
        c=self.candidate(changes={'target_cc_red':''})
        self.assertIsNone(c.amounts['target']);self.assertFalse(any(line['component']=='target' for line in c.lines))
        self.assertTrue(any('target_cc_red' in issue for issue in c.blockers))
        self.assertTrue(any('تعرفه کامل' in issue for issue in c.blockers))

    def test_invalid_role_on_blocks(self):
        c=self.candidate(role='employee');self.assertIsNone(c.amounts['target'])
        self.assertIn('سمت تارگت نامعتبر',c.blockers)
