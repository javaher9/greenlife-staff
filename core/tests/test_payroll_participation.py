from datetime import date
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from core.models import Branch, EmployeeProfile, PayrollSnapshot, PayrollRule
from core.payroll_review_models import PayrollParticipation,PayrollReviewVersion,PayrollBankAccount
from core.payroll_participation import participating_profiles
from core.payroll_bank_export import BankExportBlocked

@override_settings(PAYROLL_MANAGE_USERNAMES={'synthetic-payroll-actor'},PAYROLL_OWNER_USERNAMES=set(),PAYROLL_VIEW_USERNAMES={'synthetic-payroll-viewer'},PAYROLL_BANK_EXPORT_USERNAMES={'synthetic-payroll-actor'})
class PayrollParticipationTests(TestCase):
    start=date(2026,12,22)
    before=date(2026,11,22)
    def setUp(self):
        self.actor=User.objects.create_user('synthetic-payroll-actor',first_name='Synthetic',last_name='Actor');self.actor.profile.role='admin';self.actor.profile.save()
        self.viewer=User.objects.create_user('synthetic-payroll-viewer')
        self.user=User.objects.create_user('synthetic-payroll-worker',first_name='Synthetic',last_name='Excluded');self.p=self.user.profile
        self.other=User.objects.create_user('synthetic-payroll-other',first_name='Synthetic',last_name='Included').profile
        self.branch=Branch.objects.create(name='Synthetic branch')
        for p in (self.p,self.other):p.branch=self.branch;p.role='employee';p.save()
        self.client.force_login(self.actor)
        self.url=reverse('payroll_review')
        self.detail=reverse('payroll_review_employee',args=[self.p.pk])
        self.query='?jy=1405&jm=10'
        self.oldquery='?jy=1405&jm=9'
        self.snap=PayrollSnapshot.objects.create(profile=self.p,month_start=self.start,net_salary_toman=Decimal('123'),closed_by=self.actor)
        self.prior=PayrollSnapshot.objects.create(profile=self.p,month_start=self.before,net_salary_toman=Decimal('75'),closed_by=self.actor)
        PayrollSnapshot.objects.create(profile=self.other,month_start=self.start,net_salary_toman=Decimal('321'),closed_by=self.actor)
    def decision(self,include='no',query=None):
        with patch('core.payroll_review_views.timezone.localdate',return_value=date(2026,12,30)):
            return self.client.post(self.detail+(query or self.query),{'action':'payroll_participation','included':include,'reason':'Synthetic administrative choice','attested':'on'})
    def test_default_and_effective_exclusion_unchanged_snapshots(self):
        self.assertIn(self.p.pk,list(participating_profiles(EmployeeProfile.objects.all(),self.start).values_list('pk',flat=True)))
        self.assertEqual(self.decision().status_code,302)
        self.assertEqual(PayrollParticipation.objects.count(),1)
        row=PayrollParticipation.objects.get();self.assertEqual(row.profile,self.p);self.assertEqual(row.created_by,self.actor);self.assertFalse(row.included)
        self.assertTrue(User.objects.get(pk=self.user.pk).is_active);self.assertTrue(EmployeeProfile.objects.get(pk=self.p.pk).is_active)
        self.assertEqual(PayrollReviewVersion.objects.count(),0);self.assertEqual(PayrollRule.objects.count(),0)
        self.snap.refresh_from_db();self.prior.refresh_from_db();self.assertEqual(self.snap.net_salary_toman,123);self.assertEqual(self.prior.net_salary_toman,75)
        r=self.client.get(self.url+self.query);self.assertNotIn(self.p.pk,[x['profile'].pk for x in r.context['rows']]);self.assertEqual(r.context['summary']['closed'],Decimal('321'))
        r=self.client.get(self.url+self.oldquery);self.assertIn(self.p.pk,[x['profile'].pk for x in r.context['rows']]);self.assertEqual(r.context['summary']['closed'],75)
        r=self.client.get(self.detail+self.query);self.assertContains(r,'خارج از فهرست این ماه');self.assertIsNone(r.context['candidate']);self.assertFalse(r.context['bank_edit']);self.assertNotContains(r,'ذخیره نسخه قرارداد')
        self.assertEqual(self.client.post(self.detail+self.query,{'action':'verify_iban'}).status_code,403)
        self.assertEqual(self.client.post(self.detail+self.query,{'action':'review_evidence'}).status_code,403)
        self.assertEqual(self.decision('yes').status_code,302);self.assertEqual(PayrollParticipation.objects.count(),2)
        self.assertIn(self.p.pk,[x['profile'].pk for x in self.client.get(self.url+self.query).context['rows']])
    def test_permissions_temporal_and_legacy(self):
        self.assertEqual(self.decision('no',self.oldquery).status_code,403)
        self.client.force_login(self.viewer);self.assertEqual(self.decision().status_code,403);self.assertEqual(PayrollParticipation.objects.count(),0)
        self.client.force_login(self.actor);self.assertEqual(self.decision().status_code,302)
        r=self.client.get(reverse('payroll_dashboard')+self.query);self.assertNotIn(self.p.pk,[x['profile'].pk for x in r.context['rows']]);self.assertEqual(self.client.get(reverse('payroll_dashboard')+self.query+'&employee='+str(self.p.pk)).status_code,404)
        self.assertEqual(self.client.post(reverse('payroll_dashboard')+self.query,{'action':'save_rule','profile_id':self.p.pk}).status_code,302) # existing locked month gate
        self.assertEqual(PayrollRule.objects.count(),0)
    def test_bank_export_uses_same_scope(self):
        self.assertEqual(self.decision().status_code,302)
        with patch('core.payroll_review_views.bank_export_records',side_effect=BankExportBlocked('synthetic')) as records:
            r=self.client.post(reverse('payroll_review_export',args=['bank'])+self.query)
            self.assertEqual(r.status_code,409)
            self.assertEqual(list(records.call_args.args[0].values_list('profile_id',flat=True)),[self.other.pk])
        # No unrelated missing-account rows should block an internal output after exclusion.
        # Internal XLSX/PDF query is tested via the exact account lookup sequence.
        for kind in ('excel','pdf'):
            with patch('core.payroll_review_views.PayrollBankAccount.objects.filter',return_value=PayrollBankAccount.objects.none()) as lookup:
                r=self.client.get(reverse('payroll_review_export',args=[kind])+self.query)
                self.assertEqual(r.status_code,409);self.assertEqual(lookup.call_args.kwargs['profile'],self.other)
    def test_self_roster_exclusion_keeps_manager_access_and_rejects_live_edits(self):
        own=reverse('payroll_review_employee',args=[self.actor.profile.pk])
        with patch('core.payroll_review_views.timezone.localdate',return_value=date(2026,12,30)):
            self.assertEqual(self.client.post(own+self.query,{'action':'payroll_participation','included':'no','reason':'Synthetic administrative choice','attested':'on'}).status_code,302)
        self.assertEqual(self.client.get(self.url+self.query).status_code,200)
        self.actor.refresh_from_db();self.assertTrue(self.actor.is_active);self.assertEqual(self.actor.profile.role,'admin')
        self.assertNotIn(self.actor.profile.pk,[x['profile'].pk for x in self.client.get(self.url+self.query).context['rows']])
        self.assertEqual(self.decision().status_code,302)
        PayrollSnapshot.objects.filter(month_start=self.start).delete() # synthetic fixtures only; verify open month legacy gate
        self.assertEqual(self.client.post(reverse('payroll_dashboard')+self.query,{'action':'save_rule','profile_id':self.p.pk}).status_code,404)
        self.assertEqual(self.client.post(reverse('payroll_dashboard')+self.query,{'action':'save_adjustment','profile_id':self.p.pk}).status_code,404)
        self.assertEqual(PayrollRule.objects.count(),0)
