from datetime import time, timedelta
import os
from pathlib import Path
from decimal import Decimal
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from core.models import (Branch, EmployeeProfile, FinancialTransaction, ReferralLead,
                         ReferralProfile, VisitAppointment)
from core.verified_flower_sales import verified_flower_sales

class VerifiedFlowerSalesTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name='Test branch')
        self.a = self.make_user('flower-a', 'call_center')
        self.b = self.make_user('flower-b', 'call_center')
        self.consultant = self.make_user('consultant-test', 'consultant')
        source = User.objects.create_user('source-test')
        self.source = ReferralProfile.objects.create(user=source, referral_code='GLFLOWERTEST', created_by=source)
        self.lead, self.visit = self.book(self.a, '09120001001', 10)

    def make_user(self, name, role):
        u = User.objects.create_user(name)
        EmployeeProfile.objects.update_or_create(user=u, defaults={'role':role, 'branch':self.branch, 'is_active':True})
        return u

    def book(self, owner, phone, hour, *, backdated_lead=False):
        lead = ReferralLead.objects.create(referrer=self.source, full_name='Test person', phone=phone, assigned_to=owner.profile)
        visit = VisitAppointment.objects.create(lead=lead, branch=self.branch, full_name='Test person',
                    phone=phone, appointment_date=timezone.localdate(), appointment_time=time(hour),
                    source='call_center', created_by=owner, status='arrived')
        return lead, visit

    def receipt(self, **kw):
        fields = dict(branch=self.branch, appointment=self.visit, occurred_at=timezone.now(),
                      amount=Decimal('200000000'), entry_type='inc', review_status='approved',
                      recorded_by=self.consultant, call_center_owner=self.a, source='manual')
        fields.update(kw)
        return FinancialTransaction.objects.create(**fields)

    def report(self):
        return verified_flower_sales(FinancialTransaction.objects.all())

    def test_first_owner_locked_even_after_reassignment_and_multiple_receipts(self):
        self.receipt()
        self.receipt(amount=Decimal('50000000'))
        self.lead.assigned_to=self.b.profile
        self.lead.save(update_fields=['assigned_to'])
        r=self.report()
        self.assertEqual(r['attributed_m'], 25)
        self.assertEqual(r['flowers'][0]['owner_id'], self.a.pk)
        self.assertEqual(r['flowers'][0]['client_count'], 1)
        self.assertEqual(r['flowers'][0]['receipt_count'], 2)
        self.assertEqual(r['review_count'], 0)

    def test_mismatched_user_and_no_link_never_assigned(self):
        self.receipt(call_center_owner=self.b)
        self.receipt(appointment=None)
        r=self.report()
        self.assertEqual(r['attributed_m'], 0)
        self.assertEqual(r['unattributed_m'], 40)
        self.assertEqual(r['review_count'], 2)

    def test_pending_canceled_deposit_and_skincare_excluded(self):
        self.receipt(review_status='pending')
        self.receipt(review_status='cancelled')
        self.receipt(raw_data={'payment_kind':'call_center_deposit'})
        self.receipt(sale_reason='skin_care')
        self.receipt(sale_origin='afsariyeh', description='بیعانه')
        r=self.report()
        self.assertEqual(r['input_count'], 0)

    def test_invalid_visit_and_backdated_receipt_not_credited(self):
        self.receipt(occurred_at=timezone.now()-timedelta(days=1))
        self.visit.status='no_show'
        self.visit.save(update_fields=['status'])
        self.receipt()
        self.assertEqual(self.report()['review_count'], 2)
        self.assertEqual(self.report()['attributed_m'], 0)

    def test_same_receipt_tracking_requires_review(self):
        self.receipt(payment_method='POS', tracking_number='123')
        self.receipt(payment_method='POS', tracking_number='123')
        self.assertEqual(self.report()['attributed_m'], 0)
        self.assertEqual(self.report()['review_count'], 2)

    def test_conflicting_same_phone_across_leads_not_credited(self):
        self.receipt()
        ReferralLead.objects.filter(pk=self.lead.pk).update(created_at=timezone.now()-timedelta(days=2))
        _, second=self.book(self.b,'09120001001',11)
        self.receipt(appointment=second, call_center_owner=self.b)
        self.assertEqual(self.report()['attributed_m'], 0)
        self.assertEqual(self.report()['review_count'], 2)

    def test_approved_receipt_revoked_removed_from_report(self):
        receipt=self.receipt()
        self.assertEqual(self.report()['attributed_m'],20)
        receipt.review_status='cancelled'
        receipt.save(update_fields=['review_status'])
        self.assertEqual(self.report()['attributed_m'],0)

    def test_executive_page_is_read_only_and_not_visible_to_flower(self):
        self.receipt()
        self.receipt(appointment=None)
        self.client.force_login(self.a)
        self.assertEqual(self.client.get(reverse('executive_finance_hub')).status_code,403)
        owner=User.objects.create_superuser('admin',password='unused',email='')
        self.client.force_login(owner)
        page=self.client.get(reverse('executive_finance_hub'))
        self.assertEqual(page.status_code,200)
        self.assertContains(page,'فروش منتسب به گل‌ها | کنترل مستند')
        self.assertEqual(page.context['verified_flower_sales']['attributed_m'],20)
        self.assertEqual(page.context['verified_flower_sales']['review_count'],1)
        self.assertEqual(FinancialTransaction.objects.count(),2)
        # The browser fixture contains only the synthetic test database response.
        if os.environ.get("FLOWER_UI_QA_OUTPUT"):
            Path(os.environ["FLOWER_UI_QA_OUTPUT"]).write_bytes(page.content)
