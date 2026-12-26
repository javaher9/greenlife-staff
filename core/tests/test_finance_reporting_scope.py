from django.test import override_settings
from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.test import RequestFactory, SimpleTestCase, TestCase

from core.finance_reporting import (
    aware_start, jalali_label, resolve_reporting_scope, strict_jalali_date,
)
from core.models import Branch, EmployeeProfile, FinancialTransaction
from core.templatetags.finance_intelligence import finance_intelligence


class FinanceReportDateTests(SimpleTestCase):
    def test_persian_arabic_digits_and_actual_calendar_validation(self):
        expected = strict_jalali_date('1405/09/12')
        self.assertEqual(strict_jalali_date('۱۴۰۵/۰۹/۱۲'), expected)
        self.assertEqual(strict_jalali_date('١٤٠٥-٠٩-١٢'), expected)
        for invalid in ('1405/00/01', '1405/13/01', '1405/07/31', '1405/12/30', '1405/01/00'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                strict_jalali_date(invalid)
        self.assertEqual(jalali_label(strict_jalali_date('1403/12/30')), '1403/12/30')

    def test_previous_month_crosses_jalali_year_and_leap_month(self):
        scope = resolve_reporting_scope({'date': '1404/01/12', 'period': 'previous_month'})
        self.assertTrue(scope['valid'])
        self.assertEqual(scope['start_date'], '1403/12/01')
        self.assertEqual(scope['end_date'], '1403/12/30')
        self.assertEqual(scope['day_count'], 30)

    def test_full_month_and_month_to_date_are_distinct(self):
        full = resolve_reporting_scope({'date': '1405/09/12', 'period': 'month'})
        partial = resolve_reporting_scope({'date': '1405/09/12', 'period': 'month_to_date'})
        self.assertEqual(full['day_count'], 30)
        self.assertEqual(partial['day_count'], 12)
        self.assertEqual(partial['end_date'], '1405/09/12')

    def test_custom_dates_are_inclusive_and_sql_end_is_exclusive(self):
        scope = resolve_reporting_scope({
            'period': 'custom', 'start_date': '۱۴۰۵/۰۹/۰۱', 'end_date': '۱۴۰۵/۰۹/۱۲',
            'compare': 'previous_period',
        })
        self.assertEqual(scope['day_count'], 12)
        self.assertEqual(scope['end'].date(), strict_jalali_date('1405/09/13'))
        self.assertEqual(scope['comparison']['day_count'], 12)
        self.assertEqual(scope['comparison']['end'], scope['start'])

    def test_invalid_comparison_does_not_replace_valid_primary_scope(self):
        scope = resolve_reporting_scope({
            'date': '1405/09/12', 'period': 'month', 'compare': 'custom',
            'compare_start': '1405/08/20', 'compare_end': '1405/08/01',
        })
        self.assertTrue(scope['valid'])
        self.assertFalse(scope['comparison']['valid'])
        self.assertTrue(scope['report_errors'])

    def test_same_month_days_clamps_shorter_month_and_rejects_cross_month(self):
        scope = resolve_reporting_scope({'date': '1405/01/31', 'period': 'today', 'compare': 'same_month_days'})
        self.assertEqual(scope['comparison']['start_date'], '1404/12/29')
        self.assertEqual(scope['comparison']['end_date'], '1404/12/29')
        cross = resolve_reporting_scope({
            'period': 'custom', 'start_date': '1405/08/30', 'end_date': '1405/09/01',
            'compare': 'same_month_days',
        })
        self.assertFalse(cross['comparison']['valid'])


@override_settings(CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED=False)
class FinanceReportingScopeTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name='نیاوران')
        self.other_branch = Branch.objects.create(name='پونک')
        self.admin = self.user('finance-scope-admin', 'admin')
        self.flower = self.user('finance-scope-flower', 'call_center')
        self.other_flower = self.user('finance-scope-other-flower', 'call_center')
        self.day = strict_jalali_date('1405/09/12')
        self.factory = RequestFactory()

    def user(self, username, role, branch=None):
        user = User.objects.create_user(username)
        EmployeeProfile.objects.update_or_create(user=user, defaults={
            'role': role, 'branch': branch, 'is_active': True,
        })
        # User creation populates the reverse profile cache via its signal.
        # A fresh request user must see the role just persisted above.
        return User.objects.get(pk=user.pk)

    def receipt(self, amount='10000000', day=None, **overrides):
        values = {
            'source': 'manual', 'entry_type': 'inc', 'review_status': 'approved',
            'branch': self.branch, 'occurred_at': aware_start(day or self.day) + timedelta(hours=12),
            'amount': Decimal(amount), 'sale_reason': 'device_package', 'payment_method': 'Pos S',
        }
        values.update(overrides)
        return FinancialTransaction.objects.create(**values)

    def report(self, user=None, **params):
        request = self.factory.get('/finance/', {'date': jalali_label(self.day), 'period': 'today', **params})
        request.user = user or self.admin
        return finance_intelligence({'request': request, 'selected': self.day})

    def follow(self, url, user=None):
        parts = urlsplit(url)
        request = self.factory.get(parts.path + '?' + parts.query)
        request.user = user or self.admin
        return finance_intelligence({'request': request, 'selected': self.day})

    def test_midnight_bounds_include_last_second_but_exclude_next_day(self):
        self.receipt('20000000', occurred_at=aware_start(self.day))
        self.receipt('30000000', occurred_at=aware_start(self.day + timedelta(days=1)) - timedelta(microseconds=1))
        self.receipt('90000000', occurred_at=aware_start(self.day + timedelta(days=1)))
        self.receipt('80000000', occurred_at=aware_start(self.day) - timedelta(microseconds=1))
        report = self.report(ledger='approved')
        self.assertEqual(report['total'], Decimal('50000000'))
        self.assertEqual(report['count'], 2)
        self.assertEqual(report['external_revenue']['grand_total'], report['total'])
        self.assertEqual(report['ledger']['total'], report['total'])
        self.assertEqual(sum(row['amount'] for row in report['trend']), report['total'])
        self.assertEqual(len(report['external_revenue']['timeline']), 1)

    def test_all_dimensions_apply_to_totals_app_chart_and_ledger(self):
        dimensions = {'call_center_owner': self.flower,
                      'raw_data': {'payment_kind': 'call_center_deposit', 'lead_source': 'link'}}
        included = self.receipt('20000000', **dimensions)
        crm = self.receipt('10000000', source='crm', **dimensions)
        pending = self.receipt('40000000', review_status='pending', **dimensions)
        self.receipt('50000000', sale_reason='other', **dimensions)
        self.receipt('60000000', payment_method='CC G', **dimensions)
        self.receipt('70000000', day=self.day - timedelta(days=1), **dimensions)
        self.receipt('80000000', call_center_owner=self.other_flower,
                     raw_data={'payment_kind': 'call_center_deposit', 'lead_source': 'link'})
        self.receipt('90000000', call_center_owner=self.flower)
        filters = {'branch': 'afsariyeh', 'flower': str(self.flower.pk), 'source': 'link',
                   'service': 'device_package', 'payment_method': 'POS-S'}
        report = self.report(ledger='approved', **filters)
        self.assertEqual(report['total'], Decimal('30000000'))
        self.assertEqual(report['external_revenue']['grand_total'], Decimal('20000000'))
        self.assertEqual(report['pending_total'], Decimal('40000000'))
        self.assertEqual({row.pk for row in report['entries']}, {included.pk, crm.pk})
        self.assertEqual(report['matrix_reconciled_total'], report['total'])
        self.assertEqual(self.follow(report['manual_url'])['ledger']['total'], Decimal('20000000'))
        self.assertEqual({row.pk for row in self.follow(report['pending_url'])['entries']}, {pending.pk})
        self.assertFalse(report['funnel_available'])

    def test_comparison_uses_same_filters_and_normalizes_payment_aliases(self):
        previous_day = strict_jalali_date('1405/08/12')
        self.receipt('20000000', payment_method='CC G')
        self.receipt('30000000', payment_method='CC-G')
        self.receipt('100000000', day=previous_day, payment_method='CCG')
        self.receipt('900000000', day=previous_day, payment_method='CCG', branch=self.other_branch)
        report = self.report(branch=str(self.branch.pk), payment_method='CC-G', compare='same_month_days')
        comparison = report['comparison']
        self.assertEqual(report['total'], Decimal('50000000'))
        self.assertEqual(comparison['total'], Decimal('100000000'))
        self.assertEqual(comparison['percent_change'], Decimal('-50.0'))
        payment = next(row for row in comparison['payment_rows'] if row['code'] == 'CC G')
        self.assertEqual(payment['current_total'], report['total'])
        self.assertEqual(payment['previous_total'], comparison['total'])
        self.assertEqual(self.follow(payment['url'])['ledger']['total'], report['total'])

    def test_zero_baseline_does_not_fabricate_growth_percentage(self):
        self.receipt('20000000')
        report = self.report(compare='previous_period')
        self.assertTrue(report['comparison']['baseline_zero'])
        self.assertIsNone(report['comparison']['percent_change'])
        self.assertEqual(report['comparison']['delta'], Decimal('20000000'))
        self.assertIsNone(report['comparison']['branch_rows'][0]['percent_change'])

    def test_branch_comparison_includes_branches_that_only_have_prior_records(self):
        self.receipt('20000000')
        self.receipt('30000000', day=self.day - timedelta(days=1), branch=self.other_branch)
        report = self.report(compare='previous_period')
        rows = {row['label']: row for row in report['comparison']['branch_rows']}
        self.assertEqual(rows['پونک']['current_total'], ZERO)
        self.assertEqual(rows['پونک']['percent_change'], Decimal('-100.0'))
        self.assertEqual(sum(row['previous_total'] for row in rows.values()), report['comparison']['total'])

    def test_deposit_branch_drilldown_does_not_include_original_branch_receipts(self):
        deposit = self.receipt('20000000', raw_data={'payment_kind': 'call_center_deposit'})
        normal = self.receipt('30000000')
        report = self.report()
        rows = {row['label']: row for row in report['branch_rows']}
        self.assertEqual({row.pk for row in self.follow(rows['افسریه']['url'])['entries']}, {deposit.pk})
        self.assertEqual({row.pk for row in self.follow(rows['نیاوران']['url'])['entries']}, {normal.pk})

    def test_invalid_dates_branch_and_unknown_payment_never_broaden_scope(self):
        self.receipt('70000000')
        for params in ({'date': '1405/12/30'}, {'branch': '999999999'},
                       {'period': 'custom', 'start_date': '1405/09/12', 'end_date': '1405/09/01'}):
            with self.subTest(params=params):
                report = self.report(**params)
                self.assertFalse(report['scope_valid'])
                self.assertTrue(report['report_errors'])
                self.assertEqual(report['total'], ZERO)
                self.assertEqual(report['ledger']['total_count'], 0)
        self.assertEqual(self.report(payment_method='unknown-channel')['total'], ZERO)
        self.branch.is_active = False
        self.branch.save(update_fields=['is_active'])
        self.assertFalse(self.report(branch=str(self.branch.pk))['scope_valid'])

    def test_invalid_custom_input_remains_visible_for_correction(self):
        report = self.report(period='custom', start_date='۱۴۰۵/۰۹/۳۱', end_date='1405/09/12')
        self.assertEqual(report['query_values']['start_date'], '۱۴۰۵/۰۹/۳۱')
        self.assertFalse(report['scope_valid'])

    def test_unassigned_manager_fails_closed_and_assigned_manager_cannot_switch_branch(self):
        self.receipt('20000000')
        self.receipt('30000000', branch=self.other_branch)
        manager = self.user('finance-scope-manager-empty', 'manager')
        report = self.report(user=manager, branch=str(self.branch.pk))
        self.assertFalse(report['scope_valid'])
        self.assertEqual(report['total'], ZERO)
        self.assertEqual(list(report['entries']), [])
        self.assertEqual(list(report['branches']), [])
        self.assertEqual(list(report['flowers']), [])
        self.assertEqual(report['lead_count'], 0)
        assigned = self.user('finance-scope-manager-assigned', 'manager', self.branch)
        restricted = self.report(user=assigned, branch=str(self.other_branch.pk), ledger='approved')
        self.assertEqual(restricted['total'], Decimal('20000000'))
        self.assertEqual({row.branch_id for row in restricted['entries']}, {self.branch.pk})

    def test_ledger_pagination_and_registered_drilldown_are_exact(self):
        FinancialTransaction.objects.bulk_create([
            FinancialTransaction(source='manual', entry_type='inc', review_status='approved',
                branch=self.branch, occurred_at=aware_start(self.day) + timedelta(minutes=index),
                amount=Decimal('10000000')) for index in range(61)
        ])
        self.receipt('20000000', review_status='pending')
        self.receipt('30000000', review_status='cancelled')
        self.receipt('40000000', review_status='needs_correction')
        report = self.report(ledger='approved')
        self.assertEqual(report['ledger']['total_count'], 61)
        self.assertEqual(len(report['entries']), 60)
        next_page = self.follow(report['ledger']['next_url'])
        self.assertEqual(next_page['ledger']['page'], 2)
        self.assertEqual(len(next_page['entries']), 1)
        self.assertEqual(next_page['ledger']['total'], report['total'])
        registered = self.follow(report['registered_url'])
        self.assertEqual(registered['ledger']['total'], report['registered_total'])
        self.assertEqual(registered['ledger']['total_count'], 62)

    def test_skin_care_and_narrative_use_same_scope_without_writes(self):
        self.receipt('20000000', sale_reason='skin_care')
        self.receipt('90000000', sale_reason='skin_care', day=self.day - timedelta(days=1))
        before = list(FinancialTransaction.objects.values_list('pk', 'amount', 'review_status'))
        report = self.report(compare='previous_period')
        self.assertEqual(report['skin_care_total'], Decimal('20000000'))
        self.assertIn(jalali_label(self.day), report['narrative'])
        self.assertEqual(list(FinancialTransaction.objects.values_list('pk', 'amount', 'review_status')), before)


ZERO = Decimal('0')
