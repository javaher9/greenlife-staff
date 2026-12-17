from datetime import time, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from core.agent_revenue import revenue_by_lead
from core.models import (Branch, ConsultationPlan, FinancialTransaction, ReferralLead,
                         ReferralProfile, ReferralSale, VisitAppointment)


class AgentRevenueTests(TestCase):
    def setUp(self):
        source = ReferralProfile.objects.create(
            user=User.objects.create_user('agent-accounting'), referral_code='agent-accounting')
        self.branch = Branch.objects.create(name='agent accounting')
        self.lead = ReferralLead.objects.create(
            referrer=source, full_name='sample', phone='09000000171')
        self.other = ReferralLead.objects.create(
            referrer=source, full_name='sample', phone='09000000172')
        self.scoped = ReferralLead.objects.filter(pk=self.lead.pk)
        self.now = timezone.now() + timedelta(minutes=1)
        self.stamp = self.now - timedelta(seconds=10)
        self.visit = self.appointment(self.lead, 9)

    def appointment(self, lead, hour):
        return VisitAppointment.objects.create(
            lead=lead, full_name=lead.full_name, phone=lead.phone, branch=self.branch,
            appointment_date=timezone.localdate(), appointment_time=time(hour), status='completed')

    def receipt(self, millions, **values):
        params = dict(source='manual', entry_type='inc', review_status='approved',
                      amount=Decimal(millions) * 10000000, occurred_at=self.stamp)
        return FinancialTransaction.objects.create(**{**params, **values})

    def test_settled_invoice_covered_by_split_payments_and_deposit_counts_once(self):
        ConsultationPlan.objects.create(appointment=self.visit, status='paid',
                                        paid_at=self.stamp, final_amount_toman=10500000)
        self.receipt('2.5', appointment=self.visit, raw_data={
            'lead_id': self.lead.pk, 'payment_kind': 'call_center_deposit'})
        self.receipt(3, appointment=self.visit)
        balance = self.receipt(5, appointment=self.visit)
        with self.assertNumQueries(2):
            report = revenue_by_lead(self.scoped, self.now)
        self.assertEqual(report, {self.lead.pk: dict(
            sold=1, salesMillions=Decimal('10.5'), receivedMillions=Decimal('10.5'),
            depositMillions=Decimal('2.5'))})
        # A stale paid invoice is no longer covered after a reversal.
        FinancialTransaction.objects.filter(pk=balance.pk).update(review_status='cancelled')
        self.assertEqual(revenue_by_lead(self.scoped, self.now)[self.lead.pk], dict(
            sold=0, salesMillions=0, receivedMillions=Decimal('5.5'), depositMillions=Decimal('2.5')))

    def test_no_sale_from_mirror_deposit_or_non_final_records(self):
        ReferralSale.objects.create(lead=self.lead, status='approved', amount=95000000)
        self.scoped.update(status='won')
        self.receipt(1, raw_data={'lead_id': str(self.lead.pk), 'payment_kind': 'call_center_deposit'})
        self.receipt(2, appointment=self.visit, raw_data={'payment_kind': 'call_center_deposit'})
        for excluded in ({'review_status': 'pending'}, {'review_status': 'needs_correction'},
                         {'review_status': 'cancelled'}, {'source': 'crm'}, {'source': 'sheet'},
                         {'entry_type': 'exp'}, {'sale_reason': 'skin_care'}, {'occurred_at': self.now},
                         {'occurred_at': self.lead.created_at - timedelta(seconds=1)}):
            self.receipt(11, appointment=self.visit, **excluded)
        self.receipt(7, person_name=self.lead.full_name)
        self.assertEqual(revenue_by_lead(self.scoped, self.now)[self.lead.pk], dict(
            sold=0, salesMillions=0, receivedMillions=3, depositMillions=3))

    def test_multiple_visits_and_partial_plan_separate_collection_from_sales(self):
        self.receipt(4, appointment=self.visit)
        self.receipt(1, appointment=self.visit)
        second = self.appointment(self.lead, 10)
        self.receipt(6, appointment=second)
        plan = ConsultationPlan.objects.create(appointment=second, status='partial_paid',
                                                final_amount_toman=6000000)
        row = revenue_by_lead(self.scoped, self.now)[self.lead.pk]
        self.assertEqual(row, dict(sold=1, salesMillions=5, receivedMillions=11, depositMillions=0))
        for stamp in (None, self.now, self.lead.created_at - timedelta(seconds=1)):
            ConsultationPlan.objects.filter(pk=plan.pk).update(status='paid', paid_at=stamp)
            self.assertEqual(revenue_by_lead(self.scoped, self.now)[self.lead.pk], row)
        ConsultationPlan.objects.filter(pk=plan.pk).update(paid_at=self.stamp)
        self.assertEqual(revenue_by_lead(self.scoped, self.now)[self.lead.pk],
                         dict(row, salesMillions=11))
        for status in ('cancelled', 'no_show'):
            VisitAppointment.objects.filter(pk=second.pk).update(status=status)
            self.assertEqual(revenue_by_lead(self.scoped, self.now)[self.lead.pk], row)

    def test_original_deposit_key_wins_over_different_appointment_without_scope_leak(self):
        self.receipt(1, appointment=self.visit, raw_data={
            'payment_kind': 'call_center_deposit', 'lead_id': self.other.pk})
        self.receipt(2, appointment=self.appointment(self.other, 10))
        self.assertEqual(revenue_by_lead(self.scoped, self.now), {self.lead.pk: dict(
            sold=0, salesMillions=0, receivedMillions=0, depositMillions=0)})
        both = ReferralLead.objects.filter(pk__in=[self.lead.pk, self.other.pk])
        self.assertEqual(revenue_by_lead(both, self.now)[self.other.pk],
                         dict(sold=1, salesMillions=2, receivedMillions=3, depositMillions=1))
        self.assertEqual(revenue_by_lead(both.none(), self.now), {})
