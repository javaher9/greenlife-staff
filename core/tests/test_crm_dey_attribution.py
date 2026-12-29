from datetime import datetime
from decimal import Decimal
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from core.models import Branch, Country, EmployeeProfile, FinancialTransaction, FlowerAttributionDecision, AuditLog
from core.crm_dey_attribution import MONTH_START, crm_month_rows, source_users
from core.flower_attribution_views import annotate_income_rows, inline_version
from core.verified_flower_sales import classify_flower_receipts, effective_owner_expression

@override_settings(CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED=True)
class CRMReviewTests(TestCase):
    def setUp(self):
        self.country=Country.objects.get_or_create(code='IR',defaults={'name_english':'Iran','name_local':'ایران'})[0]
        self.branch=Branch.objects.create(name='Synthetic branch',country=self.country)
        self.admin=User.objects.create_superuser('admin',email='',password='test-only')
        self.flower=self.user('synthetic-tavana')
        self.historical=self.user('synthetic-kolkoli',active=False)
        self.consultant=self.user('synthetic-consultant',role='consultant')
        self.client.force_login(self.admin)
    def user(self,name,active=True,role='call_center'):
        u=User.objects.create_user(name,is_active=active)
        EmployeeProfile.objects.update_or_create(user=u,defaults={'country':self.country,'branch':self.branch,'role':role,'is_active':active})
        return u
    def receipt(self, **kw):
        raw={'گل':'بنفشه','تاریخ فیش پرداختی':'12/22/2026','مبلغ فیش پرداختی':'10000000','نحوه پرداخت فیش':'کارتخوان'}
        values=dict(source='crm',external_id='synthetic-'+str(FinancialTransaction.objects.count()),
            branch=self.branch,occurred_at=timezone.make_aware(datetime(2026,12,22)),
            amount=Decimal('10000000'),entry_type='inc',review_status='approved',person_name='Synthetic customer',
            payment_method='کارتخوان',raw_data=raw)
        values.update(kw);return FinancialTransaction.objects.create(**values)
    def post(self,r,flower,version=None):
        r.refresh_from_db();d=FlowerAttributionDecision.objects.filter(receipt=r).first()
        return self.client.post(reverse('flower_attribution_inline',args=[r.pk]),{'version':version or inline_version(r,d),'flower':flower.pk})
    def test_source_prefilled_not_credited(self):
        r=self.receipt();r.refresh_from_db()
        a=annotate_income_rows([r],self.admin)[0]
        self.assertTrue(a.flower_inline);self.assertEqual(a.flower_inline_selected,self.flower.pk)
        self.assertEqual(a.flower_crm_source,'بنفشه');self.assertEqual(a.flower_label,'')
        self.assertEqual(FlowerAttributionDecision.objects.count(),0)
        self.assertEqual(classify_flower_receipts(FinancialTransaction.objects.all()),{})
    def test_approval_preserves_full_receipt_and_excludes_kpi(self):
        r=self.receipt();original=FinancialTransaction.objects.values().get(pk=r.pk)
        self.assertEqual(self.post(r,self.flower).status_code,200)
        d=FlowerAttributionDecision.objects.get(receipt=r)
        self.assertIn('مطابق منبع',d.evidence)
        self.assertEqual(FinancialTransaction.objects.values().get(pk=r.pk),original)
        self.assertEqual(crm_month_rows(MONTH_START)[r.pk][3],'crm_approved')
        self.assertEqual(classify_flower_receipts(FinancialTransaction.objects.all()),{})
        self.assertEqual(AuditLog.objects.filter(action='flower_attribution_inline').count(),1)
        from core.crm_dey_attribution import boundaries
        q=FinancialTransaction.objects.annotate(owner=effective_owner_expression(*boundaries()))
        self.assertEqual(q.get(pk=r.pk).owner,self.flower.pk)
    def test_previous_month_and_next_month_forbidden(self):
        for day in [datetime(2026,12,21),datetime(2027,1,21)]:
            r=self.receipt(occurred_at=timezone.make_aware(day))
            self.assertEqual(self.post(r,self.flower).status_code,409)
    def test_inactive_original_only(self):
        r=self.receipt(raw_data={'گل':'کاملیا','تاریخ فیش پرداختی':'12/22/2026','مبلغ فیش پرداختی':'10000000'})
        choices,match=source_users(r)
        self.assertEqual(match.pk,self.historical.pk)
        self.assertEqual(self.post(r,self.historical).status_code,200)
        different=self.receipt()
        self.assertEqual(self.post(different,self.historical).status_code,409)
    def test_stale_source_not_credited(self):
        r=self.receipt();self.assertEqual(self.post(r,self.flower).status_code,200)
        r.refresh_from_db();r.raw_data['گل']='نرگس';r.save(update_fields=['raw_data'])
        self.assertIsNone(crm_month_rows(MONTH_START)[r.pk][1])
    def test_mismatch_and_duplicate_rejected(self):
        bad=self.receipt(raw_data={'گل':'بنفشه','تاریخ فیش پرداختی':'12/22/2026','مبلغ فیش پرداختی':'123'})
        self.assertEqual(self.post(bad,self.flower).status_code,409)
        same=self.receipt()
        self.receipt(source='manual',external_id='manual-synthetic')
        self.assertEqual(self.post(same,self.flower).status_code,409)
    def test_nonexecutive_cannot_post(self):
        r=self.receipt();self.client.force_login(self.consultant)
        self.assertEqual(self.post(r,self.flower).status_code,403)
    def test_local_date_and_source_display(self):
        r=self.receipt()
        response=self.client.get(reverse('finance_dashboard'),{'date':'1405/10/01','period':'month','ledger':'crm_archive'})
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'CRM: بنفشه')
        self.assertContains(response,'۱۴۰۵/۱۰/۰۱')
        self.assertNotContains(response,'۱۴۰۵/۰۹/۳۰')

    def test_archived_confirmation_green_dot_and_record_survive_matching_manual_receipt(self):
        r=self.receipt()
        q={'date':'1405/10/01','period':'month','ledger':'crm_archive'}
        initial=self.client.get(reverse('finance_dashboard'),q)
        self.assertNotContains(initial,'class="flower-crm-origin-dot"')
        self.assertEqual(self.post(r,self.flower).status_code,200)
        original=FinancialTransaction.objects.values().get(pk=r.pk)
        decision=FlowerAttributionDecision.objects.values().get(receipt=r)
        self.receipt(source='manual',external_id='synthetic-manual-duplicate')
        page=self.client.get(reverse('finance_dashboard'),q)
        self.assertContains(page,'class="flower-crm-origin-dot"',count=1)
        self.assertContains(page,'بایگانی CRM')
        report=page.context['finance_report']
        self.assertEqual(report['total'],r.amount)
        self.assertEqual(report['matrix_reconciled_total'],r.amount)
        self.assertEqual(report['matrix_attributed_total'],Decimal(0))
        self.assertEqual({x.pk for x in report['entries']},{r.pk})
        by_flower=self.client.get(reverse('finance_dashboard'),{**q,'flower':self.flower.pk})
        self.assertEqual({x.pk for x in by_flower.context['finance_report']['entries']},{r.pk})
        self.assertEqual(FinancialTransaction.objects.values().get(pk=r.pk),original)
        self.assertEqual(FlowerAttributionDecision.objects.values().get(receipt=r),decision)
