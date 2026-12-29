"""The live top plaques report exactly the same scoped receipt states as HTML."""
from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from core.finance_reporting import aware_start, strict_jalali_date
from core.models import Attendance, Branch, EmployeeProfile, FinancialTransaction
from core.templatetags.finance_intelligence import finance_intelligence, finance_live_summary


@override_settings(CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED=False)
class FinanceLiveSummaryTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name='نیاوران')
        self.other_branch = Branch.objects.create(name='پونک')
        self.admin = self.user('live-finance-admin', 'admin', self.branch)
        self.flower = self.user('live-finance-flower', 'call_center')
        self.day = strict_jalali_date('1405/09/12')
        self.client.force_login(self.admin)
        self.factory = RequestFactory()

    def user(self, username, role, branch=None):
        user = User.objects.create_user(username)
        EmployeeProfile.objects.update_or_create(user=user, defaults={
            'role': role, 'branch': branch, 'is_active': True,
        })
        return User.objects.get(pk=user.pk)

    def receipt(self, amount='10000000', **overrides):
        values = {
            'source': 'manual', 'entry_type': 'inc', 'review_status': 'pending',
            'branch': self.branch, 'occurred_at': aware_start(self.day) + timedelta(hours=12),
            'amount': Decimal(amount), 'payment_method': 'Pos S',
            'sale_reason': 'device_package', 'person_name': 'Synthetic private receipt',
        }
        values.update(overrides)
        return FinancialTransaction.objects.create(**values)

    def summary(self, **params):
        return self.client.get('/finance/summary/', {
            'date': '1405/09/12', 'period': 'today', **params,
        })

    def report(self, **params):
        request = self.factory.get('/finance/', {
            'date': '1405/09/12', 'period': 'today', **params,
        })
        request.user = self.admin
        return finance_intelligence({'request': request})

    def test_registration_then_approval_moves_amount_between_plaques_once(self):
        before = self.summary().json()
        receipt = self.receipt('500000000')
        pending = self.summary().json()
        self.assertEqual(pending['totals']['unapproved_amount'], '50')
        self.assertEqual(pending['totals']['unapproved_count'], 1)
        self.assertEqual(pending['totals']['approved_amount'], '0')
        self.assertNotEqual(before['revision'], pending['revision'])

        receipt.review_status = 'approved'
        receipt.reviewed_at = timezone.now()
        receipt.save(update_fields=['review_status', 'reviewed_at', 'synced_at'])
        approved = self.summary().json()
        self.assertEqual(approved['totals']['unapproved_amount'], '0')
        self.assertEqual(approved['totals']['unapproved_count'], 0)
        self.assertEqual(approved['totals']['approved_amount'], '50')
        self.assertEqual(approved['totals']['approved_count'], 1)
        self.assertEqual(approved['totals']['average_amount'], '50')
        self.assertNotEqual(pending['revision'], approved['revision'])
        self.assertEqual(FinancialTransaction.objects.count(), 1)

    def test_unapproved_includes_corrections_but_not_cancelled_or_expenses(self):
        pending = self.receipt('20000000')
        correction = self.receipt('30000000', review_status='needs_correction')
        self.receipt('40000000', review_status='approved', source='crm')
        self.receipt('70000000', review_status='cancelled')
        self.receipt('90000000', entry_type='exp')
        data = self.summary().json()['totals']
        self.assertEqual(data['unapproved_amount'], '5')
        self.assertEqual(data['unapproved_count'], 2)
        self.assertEqual(data['pending_count'], 1)
        self.assertEqual(data['correction_count'], 1)
        self.assertEqual(data['approved_amount'], '4')

        report = self.report()
        self.assertEqual(report['unapproved_total'], Decimal('50000000'))
        target = urlsplit(report['unapproved_url'])
        request = self.factory.get(target.path + '?' + target.query)
        request.user = self.admin
        detail = finance_intelligence({'request': request})
        self.assertEqual(detail['ledger']['mode'], 'unapproved')
        self.assertEqual(detail['ledger']['total'], report['unapproved_total'])
        self.assertEqual({row.pk for row in detail['entries']}, {pending.pk, correction.pk})

    def test_all_report_filters_and_inclusive_date_edges_apply_to_live_totals(self):
        fields = {'call_center_owner': self.flower,
                  'raw_data': {'payment_kind': 'call_center_deposit', 'lead_source': 'link'}}
        self.receipt('20000000', **fields)
        self.receipt('30000000', review_status='approved', source='crm', **fields)
        self.receipt('40000000', review_status='approved', payment_method='POS-S',
                     occurred_at=aware_start(self.day + timedelta(days=1)) - timedelta(microseconds=1), **fields)
        self.receipt('60000000', occurred_at=aware_start(self.day + timedelta(days=1)), **fields)
        self.receipt('70000000', payment_method='CC G', **fields)
        self.receipt('80000000', sale_reason='other', **fields)
        self.receipt('90000000', call_center_owner=self.flower)
        filters = {'date': '۱۴۰۵/۰۹/۱۲', 'period': 'custom',
                   'start_date': '۱۴۰۵/۰۹/۱۲', 'end_date': '۱۴۰۵/۰۹/۱۲',
                   'branch': 'afsariyeh', 'flower': self.flower.pk,
                   'source': 'link', 'service': 'device_package', 'payment_method': 'POS-S'}
        response = self.summary(**filters)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        report = self.report(**filters)
        self.assertEqual(data['totals']['approved_amount'], '7')
        self.assertEqual(data['totals']['unapproved_amount'], '2')
        self.assertEqual(report['total'], Decimal('70000000'))
        self.assertEqual(data['revision'], report['live_revision'])

    def test_assigned_manager_cannot_override_branch_and_unassigned_manager_fails_closed(self):
        self.receipt('20000000', review_status='approved')
        self.receipt('90000000', review_status='approved', branch=self.other_branch)
        manager = self.user('live-finance-manager', 'manager', self.branch)
        self.client.force_login(manager)
        response = self.summary(branch=self.other_branch.pk)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['totals']['approved_amount'], '2')
        self.client.force_login(self.user('live-finance-no-branch', 'manager'))
        response = self.summary(branch=self.branch.pk)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['ok'])
        self.assertEqual(response.json()['totals']['approved_count'], 0)

    def test_forbidden_role_and_anonymous_requests_do_not_receive_financial_json(self):
        self.receipt('500000000', review_status='approved')
        self.client.force_login(self.user('live-finance-internal-manager', 'internal_manager'))
        response = self.summary()
        self.assertEqual(response.status_code, 302)
        self.assertNotIn('application/json', response.get('Content-Type', ''))
        self.assertIn('no-store', response['Cache-Control'])
        self.client.logout()
        response = self.summary()
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

    def test_invalid_scope_is_an_error_and_invalid_comparison_preserves_primary(self):
        self.receipt('20000000', review_status='approved')
        for params in ({'date': '1405/12/30'}, {'branch': '999999'},
                       {'source': 'not-a-source'}, {'service': 'not-a-service'}):
            with self.subTest(params=params):
                response = self.summary(**params)
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.json()['scope_valid'])
                self.assertTrue(response.json()['errors'])
        valid_empty = self.summary(payment_method='unknown-channel')
        self.assertEqual(valid_empty.status_code, 200)
        self.assertEqual(valid_empty.json()['totals']['approved_count'], 0)
        bad_comparison = self.summary(compare='custom', compare_start='1405/08/20', compare_end='1405/08/01')
        self.assertEqual(bad_comparison.status_code, 200)
        self.assertTrue(bad_comparison.json()['ok'])
        self.assertEqual(bad_comparison.json()['totals']['approved_amount'], '2')

    def test_endpoint_is_read_only_uncached_and_contains_no_patient_details(self):
        self.receipt('123445000', review_status='approved')
        before = list(FinancialTransaction.objects.values())
        response = self.summary()
        self.assertEqual(response.status_code, 200)
        for directive in ('no-store', 'no-cache', 'private'):
            self.assertIn(directive, response['Cache-Control'])
        self.assertNotContains(response, 'Synthetic private receipt')
        self.assertEqual(response.json()['totals']['approved_amount'], '12.345')
        self.assertEqual(list(FinancialTransaction.objects.values()), before)
        self.assertEqual(self.client.post('/finance/summary/').status_code, 405)

    def test_revision_is_stable_until_receipts_change_even_if_sum_stays_equal(self):
        one = self.receipt('20000000', review_status='approved')
        two = self.receipt('30000000', review_status='approved')
        original = self.summary().json()
        self.assertEqual(self.summary().json()['revision'], original['revision'])
        one.amount, two.amount = Decimal('10000000'), Decimal('40000000')
        one.save(update_fields=['amount', 'synced_at'])
        two.save(update_fields=['amount', 'synced_at'])
        current = self.summary().json()
        self.assertEqual(current['totals'], original['totals'])
        self.assertNotEqual(current['revision'], original['revision'])

    def test_polling_uses_one_receipt_aggregate_and_ignores_ledger_only_filters(self):
        self.receipt('20000000', review_status='approved')
        self.receipt('30000000')
        request = self.factory.get('/finance/summary/', {
            'date': '1405/09/12', 'ledger': 'approved', 'ledger_payment': 'CC G',
        })
        request.user = self.admin
        # The request's role is resolved once by normal authentication.
        self.admin.profile
        with self.assertNumQueries(1):
            data = finance_live_summary(request)
        self.assertEqual(data['totals']['approved_amount'], '2')
        self.assertEqual(data['totals']['unapproved_amount'], '3')

    def clock_in(self, user, branch=None, **fields):
        now = timezone.now()
        defaults = {'date': timezone.localdate(now), 'check_in': now - timedelta(minutes=5)}
        return Attendance.objects.create(user=user, branch=branch, **{**defaults, **fields})

    def test_presence_is_current_not_a_receipt_filter_or_revision(self):
        desk = self.user('desk', 'receptionist', self.branch)
        original = self.summary().json()
        self.assertNotIn('presence', original)
        shift = self.clock_in(desk, self.other_branch, status='late')
        current = self.summary(presence='1', period='previous_month').json()
        self.assertEqual(current['presence']['desks'], {'نیاوران': False, 'پونک': True})
        shift.check_out = timezone.now()
        shift.save(update_fields=['check_out'])
        after = self.summary(presence='1', period='previous_month').json()
        self.assertFalse(after['presence']['desks']['پونک'])
        self.assertEqual(current['revision'], after['revision'])
        self.assertEqual(current['totals'], after['totals'])

    def test_desk_needs_a_local_working_receptionist(self):
        for i, fields in enumerate([
            {'check_in_location_status': 'remote'}, {'break_started_at': timezone.now()},
            {'status': 'leave'}, {'check_in': timezone.now() + timedelta(hours=1)},
            {'date': timezone.localdate() - timedelta(days=1)},
        ]):
            self.clock_in(self.user(f'desk-{i}', 'receptionist', self.branch), **fields)
        self.clock_in(self.user('other-role', 'doctor', self.branch))
        self.assertFalse(self.summary(presence='1').json()['presence']['desks']['نیاوران'])
        self.clock_in(self.user('cover', 'receptionist', self.branch))
        self.assertTrue(self.summary(presence='1').json()['presence']['desks']['نیاوران'])

    def test_team_and_control_are_independent_without_employee_details(self):
        operator = self.user('control', 'quality_control', self.other_branch)
        self.clock_in(operator)
        self.clock_in(self.flower, check_in_location_status='remote')
        self.clock_in(self.user('paused-flower', 'call_center'), break_started_at=timezone.now())
        inactive = self.user('inactive-flower', 'call_center')
        inactive.is_active = False
        inactive.save()
        self.clock_in(inactive)
        with override_settings(ANIMATED_PUMP_OPERATOR_ID=str(operator.pk)):
            data = self.summary(presence='1').json()['presence']
            self.assertEqual(data, {'desks': {'نیاوران': False, 'پونک': False},
                                    'team': {'present': 1, 'total': 2}, 'control': True})
            Attendance.objects.filter(user=operator).update(check_out=timezone.now())
            data = self.summary(presence='1').json()['presence']
            self.assertIs(data['control'], False)
            self.assertEqual(data['team']['present'], 1)
        with override_settings(ANIMATED_PUMP_OPERATOR_ID=''):
            User.objects.filter(pk__in=[operator.pk, self.admin.pk]).update(last_name='نادری')
            self.assertIsNone(self.summary(presence='1').json()['presence']['control'])

    def test_unconfigured_manual_routing_slot_does_not_inflate_team(self):
        slot, _ = User.objects.update_or_create(username='flower-gandom', defaults={'password': '!'})
        EmployeeProfile.objects.update_or_create(user=slot, defaults={'role': 'call_center', 'is_active': True})
        self.assertEqual(self.summary(presence='1').json()['presence']['team']['total'], 1)
        slot.set_password('configured-for-test')
        slot.save(update_fields=['password'])
        self.assertEqual(self.summary(presence='1').json()['presence']['team']['total'], 2)

    def test_presence_respects_manager_and_invalid_scope(self):
        self.clock_in(self.user('other-desk', 'receptionist', self.other_branch))
        self.client.force_login(self.user('restricted', 'manager', self.branch))
        response = self.summary(presence='1', branch=self.other_branch.pk)
        self.assertEqual(response.json()['presence'], {'desks': {'نیاوران': False}})
        self.assertNotIn('presence', self.summary(presence='1', date='1405/13/01').json())


@override_settings(CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED=False, CRM_INCOME_ARCHIVE_ENABLED=True)
class CRMIncomeArchiveTests(TestCase):
    def setUp(self):
        from core.crm_income_archive import CRM_INCOME_CUTOVER
        from core.models import Country
        self.cutover = CRM_INCOME_CUTOVER
        self.day = self.cutover.date()
        self.country = Country.objects.get_or_create(code='IR', defaults={'name_english':'Iran','name_local':'ایران'})[0]
        self.branch = Branch.objects.create(name='Synthetic Archive Branch A',country=self.country)
        self.other_branch = Branch.objects.create(name='Synthetic Archive Branch B',country=self.country)
        self.admin = User.objects.create_superuser('admin', email='', password='tests-only')
        self.client.force_login(self.admin)

    def receipt(self, source, amount, **kwargs):
        values = dict(source=source, entry_type='inc', review_status='approved', branch=self.branch,
                      occurred_at=self.cutover, amount=Decimal(amount), payment_method='کارتخوان',
                      person_name='Synthetic archive receipt')
        values.update(kwargs)
        return FinancialTransaction.objects.create(**values)

    def page(self, **params):
        response = self.client.get('/finance/', {'date':'1405/10/01','period':'today', **params})
        self.assertEqual(response.status_code, 200)
        return response

    def summary(self, **params):
        response = self.client.get('/finance/summary/', {'date':'1405/10/01','period':'today', **params})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_exact_cutoff_and_receipt_type_boundaries(self):
        before = self.receipt('crm', '10000000', occurred_at=self.cutover-timedelta(microseconds=1))
        shadow = self.receipt('crm', '20000000')
        manual = self.receipt('manual', '30000000')
        sheet = self.receipt('sheet', '40000000')
        expense = self.receipt('crm', '50000000', entry_type='exp')
        from core.crm_income_archive import reportable_income_rows, archived_income_rows
        queryset = FinancialTransaction.objects.all()
        self.assertEqual(set(archived_income_rows(queryset).values_list('pk',flat=True)), {shadow.pk})
        self.assertEqual(set(reportable_income_rows(queryset).values_list('pk',flat=True)), {before.pk,manual.pk,sheet.pk,expense.pk})
        self.assertEqual(FinancialTransaction.objects.count(), 5)

    def test_totals_matrix_drilldowns_archive_and_comparison_reconcile(self):
        prior = self.receipt('crm','60000000',occurred_at=self.cutover-timedelta(microseconds=1))
        shadow = self.receipt('crm','100000000',payment_method='کارتخوان')
        pending_shadow = self.receipt('crm','80000000',review_status='pending')
        manual = self.receipt('manual','30000000',payment_method='Pos S')
        sheet = self.receipt('sheet','40000000',payment_method='Cash')
        manual_pending = self.receipt('manual','50000000',review_status='pending')
        snapshot=list(FinancialTransaction.objects.order_by('pk').values())
        page=self.page(compare='previous_period')
        report=page.context['finance_report']
        self.assertEqual(report['total'],Decimal('70000000'))
        self.assertEqual(report['pending_total'],Decimal('50000000'))
        self.assertEqual(report['count'],2)
        self.assertEqual(report['matrix_reconciled_total'], report['total'])
        self.assertEqual(sum(r['amount'] for r in report['trend']),report['total'])
        self.assertEqual(sum(r['total'] for r in report['branch_rows']),report['total'])
        self.assertEqual(sum(r['total'] for r in report['payment_method_rows']),report['total'])
        self.assertEqual(report['comparison']['total'],prior.amount)
        self.assertEqual({r.pk for r in report['entries']},{manual.pk,sheet.pk,manual_pending.pk})
        self.assertContains(page,'بایگانی CRM')
        live=self.summary(compare='previous_period')
        self.assertEqual(live['totals']['approved_amount'],'7')
        self.assertEqual(live['totals']['unapproved_amount'],'5')
        self.assertEqual(live['revision'], report['live_revision'])
        for key in ('approved_url','pending_url'):
            link=report[key]
            p=self.client.get(link)
            self.assertEqual(p.status_code,200)
            want={manual.pk,sheet.pk} if key=='approved_url' else {manual_pending.pk}
            self.assertEqual({r.pk for r in p.context['finance_report']['entries']},want)
        archive=self.page(ledger='crm_archive')
        a=archive.context['finance_report']
        self.assertEqual(a['total'],report['total'])
        self.assertEqual(a['ledger']['total'],Decimal('180000000'))
        self.assertEqual({r.pk for r in a['entries']},{shadow.pk,pending_shadow.pk})
        self.assertContains(archive,'خارج از محاسبه درآمد',count=2)
        self.assertEqual(self.summary(ledger='crm_archive')['revision'],live['revision'])
        # New archive-only data must not change active summary totals or revision.
        self.receipt('crm','12000000',occurred_at=self.cutover+timedelta(hours=1))
        self.assertEqual(self.summary()['revision'],live['revision'])
        self.assertEqual(list(FinancialTransaction.objects.filter(pk__in=[r['id'] for r in snapshot]).order_by('pk').values()),snapshot)

    def test_previous_month_and_next_month_and_rollback(self):
        previous=self.receipt('crm','20000000',occurred_at=self.cutover-timedelta(microseconds=1))
        self.receipt('crm','80000000')
        next_day=aware_start(strict_jalali_date('1405/11/01'))
        self.receipt('crm','60000000',occurred_at=next_day)
        next_manual=self.receipt('manual','30000000',occurred_at=next_day)
        prev=self.page(date='1405/09/30',period='month').context['finance_report']
        self.assertEqual(prev['total'],previous.amount)
        self.assertEqual(prev['ledger']['archive_count'],0)
        after=self.page(date='1405/11/01',period='month').context['finance_report']
        self.assertEqual(after['total'],next_manual.amount)
        self.assertEqual(after['ledger']['archive_count'],1)
        whole=self.page(period='year').context['finance_report']
        self.assertEqual(whole['total'],previous.amount+next_manual.amount)
        with override_settings(CRM_INCOME_ARCHIVE_ENABLED=False):
            rolled_back=self.page(period='year').context['finance_report']
            self.assertEqual(rolled_back['total'],Decimal('190000000'))
            self.assertEqual(rolled_back['ledger']['archive_count'],0)

    def test_archive_cannot_widen_branch_payment_or_invalid_scope(self):
        own=self.receipt('crm','10000000',payment_method='نقدی')
        self.receipt('crm','90000000',branch=self.other_branch,payment_method='نقدی')
        self.receipt('crm','60000000',payment_method='کارتخوان')
        manager=User.objects.create_user(username='synthetic-archive-manager')
        manager.profile.role='manager';manager.profile.branch=self.branch;manager.profile.is_active=True;manager.profile.save()
        self.client.force_login(manager)
        result=self.page(ledger='crm_archive',branch=self.other_branch.pk,ledger_payment='Cash').context['finance_report']
        self.assertEqual({r.pk for r in result['entries']},{own.pk})
        self.assertEqual(result['total'],0)
        self.client.force_login(self.admin)
        invalid=self.page(ledger='crm_archive',date='1405/13/01').context['finance_report']
        self.assertFalse(invalid['scope_valid'])
        self.assertEqual(invalid['ledger']['total_count'],0)

    def test_finance_related_report_aggregates_keep_expenses_and_sheet(self):
        from core.finance import finance_summary, finance_visual_analytics
        from core.finance_readonly_api import totals_snapshot
        from core.daybook import build_digest
        from unittest.mock import patch
        self.receipt('crm','100000000')
        self.receipt('manual','30000000')
        self.receipt('sheet','40000000')
        self.receipt('crm','50000000',entry_type='exp')
        self.receipt('crm','80000000',review_status='pending')
        result=finance_summary(self.day)
        self.assertEqual(result['total'],Decimal('70000000'))
        self.assertEqual(result['expense_total'],Decimal('50000000'))
        self.assertEqual(result['income_count'],2)
        today=self.cutover+timedelta(hours=12)
        api=totals_snapshot(today)['total']
        self.assertEqual(Decimal(api['approved_today_manual_rial']),Decimal('30000000'))
        self.assertEqual(Decimal(api['approved_today_other_sources_rial']),Decimal('40000000'))
        overview=finance_visual_analytics(self.day)
        self.assertEqual(sum(r['today'] for r in overview['branches']),Decimal('70000000'))
        with patch('core.executive_finance_hub_views.timezone.localdate',return_value=self.day):
            executive=self.client.get('/finance/executive/')
        self.assertEqual(executive.status_code,200)
        self.assertEqual(executive.context['today_income'],Decimal('7'))
        self.assertEqual(executive.context['month_expense'],Decimal('5'))
        digest=build_digest(self.day,now=today)
        # One branch's last daily point contains only active positive income.
        branch=next(b for b in digest['branches'] if b['name']==self.branch.name)
        self.assertEqual(branch['income'][-1],7.0)
        self.assertEqual(branch['counts'][-1],2)

    def test_patient_financial_history_keeps_archive_but_total_counts_only_once(self):
        from core.models import PatientProfile
        patient=PatientProfile.objects.create(full_name='Synthetic archive patient',phone='09010000001',
                                             crm_id='synthetic-customer',home_branch=self.branch)
        self.receipt('crm','100000000',patient_ref=patient.crm_id,tracking_number='synthetic-reconciled-1')
        self.receipt('manual','100000000',patient_ref=patient.crm_id,tracking_number='synthetic-reconciled-1')
        from django.urls import reverse
        page=self.client.get(reverse('patient_360',args=[patient.pk]))
        self.assertEqual(page.status_code,200)
        self.assertEqual(page.context['approved_paid'],Decimal('100000000'))
        self.assertEqual(len(page.context['finance_rows']),2)
        self.assertContains(page,'تکرار تأییدشده؛ خارج از جمع پرداخت')

    def test_patient_lifetime_and_quick_payment_history_preserve_unmatched_archive(self):
        from datetime import time
        from django.urls import reverse
        from core.models import PatientProfile, VisitAppointment
        patient=PatientProfile.objects.create(full_name='Synthetic independent CRM receipt',phone='09010000002',
                                             crm_id='synthetic-reconcile-customer',home_branch=self.branch)
        appt=VisitAppointment.objects.create(branch=self.branch,phone=patient.phone,full_name=patient.full_name,
                         appointment_date=self.day,appointment_time=time(10))
        other=VisitAppointment.objects.create(branch=self.branch,phone='09010000003',full_name='Synthetic other',
                         appointment_date=self.day,appointment_time=time(11))
        self.receipt('crm','100000000',patient_ref=patient.crm_id)
        self.receipt('manual','100000000',appointment=appt)
        # Appointment association is authoritative over a conflicting reference.
        self.receipt('crm','700000000',appointment=other,patient_ref=patient.crm_id)
        self.receipt('crm','40000000',patient_ref=patient.crm_id,review_status='pending')
        page=self.client.get(reverse('patient_360',args=[patient.pk]))
        self.assertEqual(page.status_code,200)
        self.assertEqual(page.context['approved_paid'],Decimal('100000000'))
        self.assertEqual(page.context['pending_paid'],Decimal('0'))
        self.assertEqual(page.context['historical_gross_approved_toman'],Decimal('20000000'))
        self.assertEqual(page.context['crm_archive_unmatched_pending_toman'],Decimal('4000000'))
        self.assertEqual(len(page.context['finance_rows']),3)
        self.assertContains(page,'سابقه پرداخت، نیازمند تطبیق')
        self.assertContains(page,'مجموع اسناد تاریخی:')
        quick=self.client.get(reverse('patient_360_quick_from_appointment',args=[appt.pk]))
        self.assertEqual(quick.status_code,200)
        summary=quick.json()['patient']
        self.assertEqual(Decimal(summary['approved_total']),Decimal('100000000'))
        self.assertEqual(Decimal(summary['historical_gross_approved']),Decimal('200000000'))
        self.assertEqual(Decimal(summary['crm_archive_unmatched']),Decimal('100000000'))
        report=self.page().context['finance_report']
        self.assertEqual(report['total'],Decimal('100000000'))
