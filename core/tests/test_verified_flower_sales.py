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

    def test_consultant_proposal_and_owner_approval_only(self):
        from core.models import FlowerAttributionDecision, AuditLog
        receipt=self.receipt(appointment=None,call_center_owner=None)
        url=reverse('flower_attribution',args=[receipt.pk])
        data={'action':'propose','flower':self.b.pk,'phone':'09120001009','evidence':'سابقه مستند آزمایشی CRM'}
        self.client.force_login(self.a)
        self.assertEqual(self.client.post(url,data).status_code,403)
        self.client.force_login(self.consultant)
        self.assertEqual(self.client.post(url,data).status_code,302)
        self.assertEqual(self.client.post(url,data).status_code,403)
        self.assertEqual(self.report()['attributed_m'],0)
        self.assertEqual(self.client.post(url,{'action':'approve'}).status_code,403)
        owner=User.objects.create_superuser('admin',email='',password='unused')
        self.client.force_login(owner)
        self.assertEqual(self.client.post(url,{'action':'approve'}).status_code,302)
        d=FlowerAttributionDecision.objects.get(receipt=receipt)
        self.assertEqual((d.status,d.reviewed_by_id),('approved',owner.pk))
        self.assertEqual(self.report()['flowers'][0]['owner_id'],self.b.pk)
        self.assertEqual(self.report()['attributed_m'],20)
        receipt.refresh_from_db()
        self.assertIsNone(receipt.call_center_owner_id)
        self.assertEqual(receipt.amount,Decimal('200000000'))
        self.assertEqual(AuditLog.objects.filter(object_type='FlowerAttributionDecision',object_id=str(receipt.pk)).count(),2)

    def test_consultant_cannot_modify_existing_auto_attribution_owner_can_correct(self):
        receipt=self.receipt()
        url=reverse('flower_attribution',args=[receipt.pk])
        data={'action':'propose','flower':self.b.pk,'phone':self.lead.phone,'evidence':'نمونه مستند'}
        self.client.force_login(self.consultant)
        self.assertEqual(self.client.post(url,data).status_code,403)
        owner=User.objects.create_superuser('admin',email='',password='unused')
        self.client.force_login(owner)
        self.assertEqual(self.client.post(url,dict(data,action='correct')).status_code,302)
        self.assertEqual(self.report()['flowers'][0]['owner_id'],self.b.pk)
        receipt.refresh_from_db()
        self.assertEqual(receipt.call_center_owner_id,self.a.pk)

    def test_approval_stale_after_financial_edit_no_credit(self):
        r=self.receipt(appointment=None,call_center_owner=None)
        url=reverse('flower_attribution',args=[r.pk])
        self.client.force_login(self.consultant)
        self.client.post(url,{'action':'propose','flower':self.b.pk,'phone':'09120001009','evidence':'سابقه مستند آزمایشی'})
        owner=User.objects.create_superuser('admin',email='',password='unused')
        self.client.force_login(owner)
        r.amount=Decimal('300000000')
        r.save(update_fields=['amount'])
        self.assertEqual(self.client.post(url,{'action':'approve'}).status_code,302)
        self.assertEqual(self.report()['attributed_m'],0)
        self.assertEqual(r.flower_attribution_decision.status,'pending')

    def test_nonexecutive_manager_cannot_approve_and_other_consultant_cannot_propose(self):
        r=self.receipt(appointment=None,call_center_owner=None)
        url=reverse('flower_attribution',args=[r.pk])
        other=self.make_user('other-consultant','consultant')
        self.client.force_login(other)
        self.assertEqual(self.client.get(url).status_code,403)
        self.client.force_login(self.consultant)
        self.client.post(url,{'action':'propose','flower':self.b.pk,'phone':'09120001009','evidence':'سابقه مستند آزمایشی'})
        manager=self.make_user('other-manager','internal_manager')
        self.client.force_login(manager)
        self.assertEqual(self.client.post(url,{'action':'approve'}).status_code,403)
        self.assertEqual(self.report()['attributed_m'],0)

    def test_approved_exception_activates_target_without_duplicate_accounting(self):
        from core.sales_target_views import _flower_branch_sales, _combined_enabled
        from core.jalali import gregorian_to_jalali, jalali_to_gregorian
        from datetime import date
        day=timezone.localdate()
        y,m,_=gregorian_to_jalali(day.year,day.month,day.day)
        ny,nm=(y+1,1) if m==12 else (y,m+1)
        start=date(*jalali_to_gregorian(y,m,1));end=date(*jalali_to_gregorian(ny,nm,1))
        r=self.receipt(appointment=None,call_center_owner=None)
        url=reverse('flower_attribution',args=[r.pk])
        self.client.force_login(self.consultant)
        self.client.post(url,{'action':'propose','flower':self.b.pk,'phone':'09120001009','evidence':'سابقه مستند آزمایشی'})
        with self.settings(CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED=True):
            self.assertTrue(_combined_enabled(start))
            self.assertEqual(sum(_flower_branch_sales(start,end).values()),0)
            owner=User.objects.create_superuser('admin',email='',password='unused')
            self.client.force_login(owner)
            self.client.post(url,{'action':'approve'})
            self.assertEqual(_flower_branch_sales(start,end)[self.b.pk,self.branch.pk],Decimal('200000000'))
            self.assertEqual(FinancialTransaction.objects.count(),1)
            self.assertEqual(FinancialTransaction.objects.get(pk=r.pk).amount,Decimal('200000000'))

    def test_income_ledger_shows_proposal_and_owner_buttons(self):
        r=self.receipt(appointment=None,call_center_owner=None)
        url=reverse('flower_attribution',args=[r.pk])
        self.client.force_login(self.consultant)
        self.assertContains(self.client.get(reverse('finance_entry')),url)
        self.client.post(url,{'action':'propose','flower':self.b.pk,'phone':'09120001009','evidence':'سابقه مستند آزمایشی'})
        owner=User.objects.create_superuser('admin',email='',password='unused')
        self.client.force_login(owner)
        page=self.client.get(reverse('finance_dashboard'))
        self.assertContains(page,url)
        self.assertContains(page,'در انتظار تأیید')

    def test_approved_manual_exception_appears_in_income_matrix_and_filter(self):
        r=self.receipt(appointment=None,call_center_owner=None)
        url=reverse('flower_attribution',args=[r.pk])
        self.client.force_login(self.consultant)
        self.client.post(url,{'action':'propose','flower':self.b.pk,'phone':'09120001009','evidence':'سابقه مستند آزمایشی'})
        owner=User.objects.create_superuser('admin',email='',password='unused')
        self.client.force_login(owner)
        self.client.post(url,{'action':'approve'})
        page=self.client.get(reverse('finance_dashboard'),{'flower':self.b.pk})
        self.assertEqual(page.context['finance_report']['total'],Decimal('200000000'))
        self.assertEqual({x.pk for x in page.context['finance_report']['entries']},{r.pk})
        self.assertContains(page,'تأیید مدیریت')
        self.assertEqual(self.client.get(reverse('finance_dashboard'),{'flower':self.a.pk}).context['finance_report']['total'],0)
        r.amount=Decimal('300000000')
        r.save(update_fields=['amount'])
        self.assertEqual(self.report()['attributed_m'],0)
        self.assertEqual(self.client.get(reverse('finance_dashboard'),{'flower':self.b.pk}).context['finance_report']['total'],0)

    def test_paid_invoice_without_receipt_gets_no_target_credit_and_deposit_not_doubled(self):
        from core.models import ConsultationPlan
        from core.sales_target_views import _flower_branch_sales
        from core.jalali import gregorian_to_jalali,jalali_to_gregorian
        from datetime import date
        day=timezone.localdate()
        y,m,_=gregorian_to_jalali(day.year,day.month,day.day)
        ny,nm=(y+1,1) if m==12 else (y,m+1)
        start=date(*jalali_to_gregorian(y,m,1));end=date(*jalali_to_gregorian(ny,nm,1))
        ConsultationPlan.objects.create(appointment=self.visit,status='paid',final_amount_toman=80000000,paid_at=timezone.now())
        self.receipt(amount=Decimal('500000000'),raw_data={'payment_kind':'call_center_deposit'})
        self.assertEqual(sum(_flower_branch_sales(start,end).values()),0)
        self.receipt(amount=Decimal('300000000'))
        self.assertEqual(_flower_branch_sales(start,end)[self.a.pk,self.branch.pk],Decimal('300000000'))

    def _entry_form(self, **overrides):
        from core.jalali import format_jalali
        data={'date':format_jalali(timezone.localdate()),'entry_type':'inc',
              'person_name':'Test direct','amount':'200000000','sale_reason':'device_package',
              'sale_origin':'branch_walk_in','payment_method':'Cash','cash_currency':'IRR',
              'proposed_flower':self.b.pk,'flower_phone':'09120001009','flower_evidence':'سابقه تماس آزمایشی'}
        data.update(overrides)
        return self.client.post(reverse('finance_entry'),data)

    def test_entry_proposal_atomic_pending_and_executive_only(self):
        from core.models import FlowerAttributionDecision
        from uuid import uuid4
        self.client.force_login(self.consultant)
        page=self.client.get(reverse('finance_entry'))
        self.assertContains(page,'name="proposed_flower"')
        token=uuid4().hex
        self.assertEqual(self._entry_form(submission_token=token).status_code,302)
        self.assertEqual(self._entry_form(submission_token=token).status_code,302)
        r=FinancialTransaction.objects.get(recorded_by=self.consultant)
        d=FlowerAttributionDecision.objects.get(receipt=r)
        self.assertEqual(d.status,'pending')
        self.assertEqual(d.flower_id,self.b.pk)
        self.assertEqual(r.review_status,'pending')
        self.assertIsNone(r.call_center_owner_id)
        self.assertEqual(self.report()['attributed_m'],0)
        self.assertContains(self.client.get(reverse('finance_entry')),'گل پیشنهادی؛ در انتظار تأیید مالی')
        owner=User.objects.create_superuser('admin',password='unused',email='')
        self.client.force_login(owner)
        self.client.post(reverse('finance_entry_review',args=[r.pk,'approve']))
        self.assertEqual(self.report()['attributed_m'],0)
        self.assertContains(self.client.get(reverse('finance_dashboard')),'در انتظار تأیید')
        self.assertEqual(self.client.post(reverse('flower_attribution',args=[r.pk]),{'action':'approve'}).status_code,302)
        d.refresh_from_db()
        self.assertEqual(d.status,'approved')
        self.assertEqual(self.report()['flowers'][0]['owner_id'],self.b.pk)
        self.assertEqual(self.report()['attributed_m'],20)
        self.assertEqual(FinancialTransaction.objects.count(),1)

    def test_entry_linked_conflict_suppresses_auto_until_owner_decides(self):
        self.client.force_login(self.consultant)
        self.assertEqual(self._entry_form(appointment=self.visit.pk,sale_origin='afsariyeh',
              flower_phone='',flower_evidence='').status_code,302)
        r=FinancialTransaction.objects.get(recorded_by=self.consultant)
        self.assertEqual(r.call_center_owner_id,self.a.pk)
        self.assertEqual(r.flower_attribution_decision.phone,self.visit.phone)
        owner=User.objects.create_superuser('admin',password='unused',email='')
        self.client.force_login(owner)
        self.client.post(reverse('finance_entry_review',args=[r.pk,'approve']))
        self.assertEqual(self.report()['attributed_m'],0)
        self.client.post(reverse('flower_attribution',args=[r.pk]),{'action':'approve'})
        self.assertEqual(self.report()['flowers'][0]['owner_id'],self.b.pk)

    def test_entry_invalid_and_outside_role_do_not_create_proposals_or_receipts(self):
        self.client.force_login(self.consultant)
        for changes in ({'flower_phone':'bad'},{'flower_evidence':''},
                        {'proposed_flower':self.consultant.pk},
                        {'appointment':self.visit.pk,'flower_phone':'09120001009'}):
            self.assertEqual(self._entry_form(**changes).status_code,200)
        self.assertEqual(FinancialTransaction.objects.count(),0)
        receptionist=self.make_user('reception-test','receptionist')
        self.client.force_login(receptionist)
        self.assertNotContains(self.client.get(reverse('finance_entry')),'name="proposed_flower"')
        self.assertEqual(self._entry_form().status_code,200)
        self.assertEqual(FinancialTransaction.objects.count(),0)
