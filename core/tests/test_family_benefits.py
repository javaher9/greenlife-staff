from datetime import date
from decimal import Decimal
from django.contrib.auth.models import User
from django.test import TestCase,override_settings
from django.urls import reverse
from core.models import Country, Branch, EmployeeProfile, PayrollRule, PayrollMonthlyAdjustment, PayrollSnapshot
from core.family_benefits_models import EmployeeFamilyBenefit,FamilyBenefitRate
from core.family_benefits import family_allowance, START
from core.payroll_views import _payroll_row,_live_payroll_row
END=date(2027,1,21)
@override_settings(PAYROLL_OWNER_USERNAMES={'synthetic-family-admin'},PAYROLL_VIEW_USERNAMES={'synthetic-family-viewer'},PAYROLL_MANAGE_USERNAMES=set())
class FamilyBenefitsTests(TestCase):
    def setUp(self):
        self.country,_=Country.objects.get_or_create(code='IR',defaults={'name_english':'Iran','name_local':'ایران'})
        self.branch=Branch.objects.create(name='synthetic branch A',country=self.country)
        self.other=Branch.objects.create(name='synthetic branch B',country=self.country)
        self.admin=self.person('synthetic-family-admin','admin',self.branch)
        self.manager=self.person('synthetic-family-manager','manager',self.branch)
        self.employee=self.person('synthetic-family-employee','employee',self.branch)
        self.outside=self.person('synthetic-family-outside','employee',self.other)
        self.p=self.employee.profile
        PayrollRule.objects.create(profile=self.p,base_salary_toman=12345)
        self.client.force_login(self.admin)
        self.rate,_=FamilyBenefitRate.objects.get_or_create(effective_month=START,defaults={'marriage_rial':27130,'child_rial':9817,'approved_by':self.admin,'note':'synthetic fixture'})
    def capture(self,name,response):
        import os
        from pathlib import Path
        target=os.getenv('FAMILY_UI_QA_DIR')
        if target:Path(target,name).write_bytes(response.content)
    def person(self,name,role,branch):
        user=User.objects.create_user(name)
        EmployeeProfile.objects.update_or_create(user=user,defaults=dict(role=role,branch=branch,country=self.country,is_active=True))
        return User.objects.get(pk=user.pk)
    def fact(self,**kw):
        return EmployeeFamilyBenefit.objects.create(**dict(dict(profile=self.p,effective_month=START,marital_status='married',marriage_eligible=True,eligible_children=2,separate_from_base=True,verified_by=self.admin),**kw))
    def post(self,profile=None,**kw):
        return self.client.post(reverse('employee_family_benefit',args=[(profile or self.p).pk]),dict(dict(effective_month='1405/10/01',marital_status='married',marriage_eligible='yes',eligible_children='2',separate_from_base='on'),**kw))
    def test_seed_exact(self):
        self.assertEqual(self.rate.child_rial,9817)
        self.assertEqual(self.rate.marriage_rial,27130)
    def test_form_round_trip_and_exact_net(self):
        r=self.client.get(reverse('employee_family_benefit',args=[self.p.pk]))
        self.assertContains(r,'تعداد فرزندان')
        self.capture('family-profile.html',r)
        self.assertEqual(self.post().status_code,302)
        f=EmployeeFamilyBenefit.objects.get(profile=self.p)
        self.assertEqual(f.eligible_children,2);self.assertEqual(f.verified_by,self.admin)
        a=_live_payroll_row(self.p,START,END)
        self.assertEqual(a['family_child'],Decimal('1963.4'))
        self.assertEqual(a['family_marriage'],Decimal(2713))
        self.assertEqual(a['net'],Decimal('17021.4'))
    def test_single_parent(self):
        self.fact(marital_status='single',marriage_eligible=False,eligible_children=1)
        a=family_allowance(self.p,START);self.assertEqual(a['marriage'],0);self.assertEqual(a['child'],Decimal('981.7'))
    def test_unknown_not_zero(self):
        a=family_allowance(self.p,START);self.assertIsNone(a['child']);self.assertIsNone(a['marriage']);self.assertTrue(a['needs_review'])
        self.fact(eligible_children=None,marriage_eligible=False)
        self.assertIsNone(family_allowance(self.p,START)['child'])
    def test_bonus_overlap_gate(self):
        self.fact()
        adjustment=PayrollMonthlyAdjustment.objects.create(profile=self.p,month_start=START,bonus_toman=20000)
        self.assertTrue(family_allowance(self.p,START,adjustment)['needs_review'])
        adjustment.family_benefits_excluded_from_bonus=True
        self.assertFalse(family_allowance(self.p,START,adjustment)['needs_review'])
    def test_previous_snapshot_immutable(self):
        old=date(2026,11,22)
        PayrollSnapshot.objects.create(profile=self.p,month_start=old,net_salary_toman=1000,closed_by=self.admin)
        self.fact()
        self.assertEqual(_payroll_row(self.p,old,START)['net'],1000)
        self.assertIsNone(_payroll_row(self.p,old,START)['family_child'])
        self.assertEqual(_live_payroll_row(self.p,old,START)['family_total'],0)
    def test_closed_month_form_guard(self):
        PayrollSnapshot.objects.create(profile=self.p,month_start=START,net_salary_toman=1000,closed_by=self.admin)
        r=self.post();self.assertContains(r,'این ماه بسته شده است');self.assertFalse(EmployeeFamilyBenefit.objects.exists())
    def test_role_scope_no_self(self):
        self.client.force_login(self.manager)
        self.assertEqual(self.post(profile=self.outside.profile).status_code,404)
        self.assertEqual(self.post(profile=self.manager.profile).status_code,403)
        self.assertEqual(self.post().status_code,302)
        self.client.force_login(self.employee);self.assertEqual(self.post().status_code,404)
    def test_current_net_and_ui_scope(self):
        self.fact()
        self.client.force_login(self.admin)
        r=self.client.get(reverse('payroll_dashboard'),{'jy':1405,'jm':10,'employee':self.p.pk})
        self.capture('payroll-owner.html',r)
        self.assertContains(r,'حق اولاد');self.assertContains(r,'1,963.4')
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse('payroll_dashboard')).status_code,403)
        viewer=self.person('synthetic-family-viewer','internal_manager',self.branch)
        viewer.profile.preferred_theme='light';viewer.profile.save(update_fields=['preferred_theme'])
        self.client.force_login(viewer)
        self.assertContains(self.client.get(reverse('payroll_dashboard'),{'jy':1405,'jm':10}),'حق اولاد')
        self.assertContains(self.client.get(reverse('payroll_dashboard'),{'jy':1405,'jm':10}),'id="gl-account-light"');self.assertNotContains(self.client.get(reverse('payroll_dashboard'),{'jy':1405,'jm':10,'employee':self.p.pk}),'ذخیره تنظیمات حقوق')
        self.assertEqual(self.client.post(reverse('payroll_dashboard'),{'action':'close_month','jy':1405,'jm':10}).status_code,403)
        self.client.force_login(self.employee);self.assertEqual(self.client.get(reverse('payroll_dashboard')).status_code,403)
    def test_close_reject_unknown(self):
        r=self.client.post(reverse('payroll_dashboard'),{'action':'close_month','jy':1405,'jm':10})
        self.assertEqual(r.status_code,302);self.assertFalse(PayrollSnapshot.objects.filter(month_start=START).exists())
    def test_rate_effective_date(self):
        self.fact()
        new=date(2027,1,21)
        FamilyBenefitRate.objects.create(effective_month=new,marriage_rial=31790,child_rial=85230,note='synthetic approved',approved_by=self.admin)
        self.assertEqual(family_allowance(self.p,START)['child'],Decimal('1963.4'))
        self.assertEqual(family_allowance(self.p,new)['child'],Decimal(17046))

    def test_notebook_salary_privacy(self):
        from django.test import RequestFactory
        from django.utils import timezone
        from core.executive_office_context import office_context,month_bounds
        from core.models import Task
        PayrollSnapshot.objects.create(profile=self.p,month_start=month_bounds(timezone.localdate())[2],net_salary_toman=987654,closed_by=self.admin)
        req=RequestFactory().get('/my-office/?tab=salary');req.user=self.manager
        c=office_context(req,timezone.localdate(),Task.objects.none(),Task.objects.none())
        self.assertFalse(c['office_payroll_allowed']);self.assertEqual(c['office_tab'],'today');self.assertFalse(c['office_salary']['people'])
        req.user=self.admin;c=office_context(req,timezone.localdate(),Task.objects.none(),Task.objects.none())
        self.assertTrue(c['office_payroll_allowed']);self.assertEqual(c['office_salary']['people'][0]['net'],'987,654')
    def test_missing_or_unapproved_rate_does_not_calculate(self):
        self.fact()
        self.rate.approved_by=None;self.rate.save()
        self.assertTrue(family_allowance(self.p,START)['needs_review'])
        self.assertIsNone(family_allowance(self.p,START)['child'])
        self.rate.delete()
        self.assertIsNone(family_allowance(self.p,START)['marriage'])
