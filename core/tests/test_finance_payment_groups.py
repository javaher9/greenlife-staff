"""Payment families reconcile identically in cards, reports and drilldowns."""
from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase

from core.finance_reporting import aware_start, jalali_label, strict_jalali_date
from core.models import Branch, EmployeeProfile, FinancialTransaction
from core.templatetags.finance_intelligence import finance_intelligence


MILLION_TOMAN = Decimal('10000000')


class FinancePaymentGroupTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name='نیاوران')
        self.other_branch = Branch.objects.create(name='پونک')
        self.admin = self.user('payment-group-admin', 'admin')
        self.day = strict_jalali_date('1405/09/14')
        self.factory = RequestFactory()

    def user(self, username, role, branch=None):
        user = User.objects.create_user(username)
        EmployeeProfile.objects.update_or_create(user=user, defaults={
            'role': role, 'branch': branch, 'is_active': True,
        })
        return User.objects.get(pk=user.pk)

    def receipt(self, millions, method, **overrides):
        values = {
            'source': 'manual', 'entry_type': 'inc', 'review_status': 'approved',
            'branch': self.branch, 'occurred_at': aware_start(self.day) + timedelta(hours=12),
            'amount': Decimal(str(millions)) * MILLION_TOMAN,
            'payment_method': method, 'sale_reason': 'device_package',
        }
        values.update(overrides)
        return FinancialTransaction.objects.create(**values)

    def report(self, user=None, **params):
        request = self.factory.get('/finance/', {
            'date': jalali_label(self.day), 'period': 'today', **params,
        })
        request.user = user or self.admin
        return finance_intelligence({'request': request, 'selected': self.day})

    def follow(self, url, user=None):
        parts = urlsplit(url)
        request = self.factory.get(parts.path + '?' + parts.query)
        request.user = user or self.admin
        return finance_intelligence({'request': request, 'selected': self.day})

    def test_cash_aliases_merge_across_sources_without_changing_receipt_states(self):
        manual = self.receipt('82', 'Cash')
        crm = self.receipt('8', 'نقدی', source='crm')
        pending = self.receipt('5', ' نقدي ', review_status='pending')
        correction = self.receipt('1', 'CASH', review_status='needs_correction')
        self.receipt('20', 'نقدی', review_status='cancelled')
        self.receipt('30', 'Cash', entry_type='exp')
        before = list(FinancialTransaction.objects.values())

        report = self.report()
        cash_rows = [row for row in report['payment_method_rows'] if row['label'] == 'نقدی']
        self.assertEqual(len(cash_rows), 1)
        cash = cash_rows[0]
        self.assertEqual(cash['code'], 'Cash')
        self.assertEqual(cash['total'], Decimal('90') * MILLION_TOMAN)
        self.assertEqual(cash['count'], 2)
        self.assertEqual(sum(row['total'] for row in report['payment_method_rows']), report['total'])
        detail = self.follow(cash['url'])
        self.assertEqual({row.pk for row in detail['entries']}, {manual.pk, crm.pk})
        self.assertEqual(detail['ledger']['total'], cash['total'])

        filtered = self.report(payment_method='نقدي', ledger='unapproved')
        self.assertEqual(filtered['total'], cash['total'])
        self.assertEqual(filtered['unapproved_total'], Decimal('6') * MILLION_TOMAN)
        self.assertEqual({row.pk for row in filtered['entries']}, {pending.pk, correction.pk})
        self.client.force_login(self.admin)
        response = self.client.get('/finance/summary/', {
            'date': jalali_label(self.day), 'period': 'today', 'payment_method': 'نقدی',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['totals']['approved_amount'], '90')
        self.assertEqual(response.json()['totals']['unapproved_amount'], '6')
        self.assertEqual(list(FinancialTransaction.objects.values()), before)

    def test_every_payment_card_and_report_filter_select_the_same_receipts(self):
        fixtures = {
            'Pos S': [('Pos S', '30'), (' کارت\u200cخوان S ', '20')],
            'Pos H': [('pos-h', '40')],
            'POS': [('کارتخوان', '50'), ('POS', '2')],
            'CC S': [('CC S', '10'), ('كارت به كارت S', '15')],
            'CC P': [('cc-p', '20')],
            'CC': [('کارت به کارت', '25'), ('CC', '3')],
            'Cash': [('Cash', '12'), ('نقدي', '8')],
            'LINK': [('LINK', '14')],
            'Bank Transfer': [('Bank Transfer', '11')],
            'TRANSFER': [('TRANSFER', '7')],
            'FUTURE-CHANNEL': [('FUTURE-CHANNEL', '6')],
        }
        expected = {}
        for code, items in fixtures.items():
            receipts = [self.receipt(amount, method) for method, amount in items]
            expected[code] = {
                'ids': {row.pk for row in receipts},
                'total': sum((row.amount for row in receipts), Decimal('0')),
            }
        self.receipt('999', 'کارتخوان S', review_status='pending')
        self.receipt('999', 'کارت به کارت', review_status='cancelled')

        report = self.report()
        rows = {row['code']: row for row in report['payment_method_rows']}
        self.assertEqual(set(rows), set(fixtures) | {'CC G'})
        self.assertEqual(sum(row['total'] for row in rows.values()), report['total'])
        self.assertEqual(rows['POS']['label'], 'POS · نوع نامشخص')
        self.assertEqual(rows['CC']['label'], 'CC · مقصد نامشخص')
        for code, values in expected.items():
            with self.subTest(code=code):
                row = rows[code]
                self.assertEqual(row['total'], values['total'])
                self.assertEqual(row['count'], len(values['ids']))
                detail = self.follow(row['url'])
                self.assertEqual({entry.pk for entry in detail['entries']}, values['ids'])
                self.assertEqual(detail['ledger']['total'], values['total'])
                self.assertEqual(detail['total'], report['total'])
                filtered = self.report(payment_method=code, ledger='approved')
                self.assertEqual(filtered['total'], values['total'])
                self.assertEqual({entry.pk for entry in filtered['entries']}, values['ids'])

    def test_manager_payment_filters_keep_branch_and_service_scope(self):
        one = self.receipt('7', 'Cash')
        two = self.receipt('3', 'نقدی', source='crm')
        self.receipt('80', 'نقدی', branch=self.other_branch)
        self.receipt('20', 'Cash', sale_reason='skin_care')
        self.receipt('30', 'Pos S')
        manager = self.user('payment-group-manager', 'manager', self.branch)
        report = self.report(user=manager, branch=str(self.other_branch.pk),
                             service='device_package', payment_method='نقدی', ledger='approved')
        self.assertEqual(report['total'], Decimal('10') * MILLION_TOMAN)
        self.assertEqual({row.pk for row in report['entries']}, {one.pk, two.pk})
        cash = next(row for row in report['payment_method_rows'] if row['code'] == 'Cash')
        detail = self.follow(cash['url'], user=manager)
        self.assertEqual(detail['ledger']['total'], report['total'])
        self.assertEqual({row.pk for row in detail['entries']}, {one.pk, two.pk})

    def test_comparison_merges_current_and_previous_cash_aliases_consistently(self):
        self.receipt('82', 'Cash')
        self.receipt('8', 'نقدی', source='crm')
        previous = aware_start(self.day - timedelta(days=1)) + timedelta(hours=12)
        self.receipt('50', 'نقدي', occurred_at=previous, source='crm')
        self.receipt('10', 'Cash', occurred_at=previous)
        self.receipt('100', 'Pos S', occurred_at=previous)
        self.receipt('200', 'نقدی', occurred_at=previous, review_status='pending')

        report = self.report(payment_method='نقدی', compare='previous_period')
        self.assertEqual(report['total'], Decimal('90') * MILLION_TOMAN)
        self.assertEqual(report['comparison']['total'], Decimal('60') * MILLION_TOMAN)
        self.assertEqual(report['comparison']['percent_change'], Decimal('50.0'))
        cash = next(row for row in report['comparison']['payment_rows'] if row['code'] == 'Cash')
        self.assertEqual(cash['current_total'], report['total'])
        self.assertEqual(cash['previous_total'], report['comparison']['total'])
        self.assertEqual(self.follow(cash['url'])['ledger']['total'], report['total'])

    def test_current_method_wins_over_stale_snapshots_and_ambiguous_metadata(self):
        corrected_pos = self.receipt('10', 'Pos H', raw_data={'payment_method': 'Pos S'},
                                     receipt_analysis={'selected_destination': 'Pos S'})
        corrected_cc = self.receipt('20', 'CC P', raw_data={'payment_method': 'CC S'},
                                    receipt_analysis={'selected_destination': 'CC S'})
        unresolved_pos = self.receipt('30', 'کارتخوان', source='crm',
                                      raw_data={'payment_method': 'Pos S'},
                                      terminal_or_payee='Synthetic terminal 1234')
        unresolved_cc = self.receipt('40', 'کارت به کارت', source='crm',
                                     receipt_analysis={'selected_destination': 'CC S'},
                                     destination_card='Synthetic card 4321')
        before = list(FinancialTransaction.objects.values())
        report = self.report()
        expected = {'Pos H': corrected_pos, 'CC P': corrected_cc,
                    'POS': unresolved_pos, 'CC': unresolved_cc}
        rows = {row['code']: row for row in report['payment_method_rows']}
        self.assertNotIn('Pos S', rows)
        self.assertNotIn('CC S', rows)
        for code, receipt in expected.items():
            with self.subTest(code=code):
                self.assertEqual(rows[code]['total'], receipt.amount)
                self.assertEqual({row.pk for row in self.follow(rows[code]['url'])['entries']}, {receipt.pk})
        self.assertEqual(list(FinancialTransaction.objects.values()), before)

    def test_fixed_payment_card_has_all_supported_methods_on_empty_day(self):
        from core.templatetags.finance_intelligence import FIXED_PAYMENT_CARD_CODES
        report = self.report()
        rows = report['payment_card_rows']
        self.assertEqual(tuple(row['code'] for row in rows), FIXED_PAYMENT_CARD_CODES)
        self.assertTrue(all(row['total'] == 0 and row['count'] == 0
                            and row['relative'] == 0 and row['is_zero'] for row in rows))
        for row in rows:
            self.assertEqual(self.follow(row['url'])['ledger']['total_count'], 0)
        self.client.force_login(self.admin)
        page = self.client.get('/finance/', {'date': jalali_label(self.day), 'period': 'today'})
        self.assertEqual(page.status_code, 200)
        for code in FIXED_PAYMENT_CARD_CODES:
            self.assertContains(page, f'data-payment-code="{code}"')
        for name in ('نیاوران', 'پونک', 'اصفهان', 'کال‌سنتر'):
            self.assertContains(page, f'data-app-branch="{name}"')

    def test_fixed_cards_preserve_exact_totals_and_call_center_drilldown(self):
        from core.templatetags.finance_intelligence import FIXED_PAYMENT_CARD_CODES
        pos = self.receipt('12', 'Pos S', branch=self.other_branch)
        deposit = self.receipt('3', 'Cash', raw_data={'payment_kind': 'call_center_deposit'})
        pending = self.receipt('100', 'Pos H', review_status='pending')
        legacy = self.receipt('2', 'کارتخوان')
        report = self.report()
        rows = {row['code']: row for row in report['payment_card_rows']}
        self.assertEqual(set(rows), set(FIXED_PAYMENT_CARD_CODES) | {'POS'})
        self.assertEqual(rows['Pos H']['total'], 0)
        self.assertEqual(rows['Pos H']['relative'], 0)
        self.assertEqual(self.follow(rows['Pos H']['url'])['ledger']['total_count'], 0)
        self.assertEqual(sum(row['total'] for row in rows.values()), report['total'])
        branches = report['external_revenue']['card_branches']
        self.assertEqual([row['name'] for row in branches],
                         ['نیاوران', 'پونک', 'اصفهان', 'کال‌سنتر'])
        self.assertEqual(sum(row['total'] for row in branches),
                         report['external_revenue']['grand_total'])
        self.assertEqual(branches[2]['total'], 0)
        self.assertEqual(branches[2]['relative'], 0)
        self.assertEqual({row.pk for row in self.follow(branches[3]['url'])['entries']},
                         {deposit.pk})
        self.assertEqual({row.pk for row in self.follow(branches[1]['url'])['entries']},
                         {pos.pk})
        self.assertEqual({row.pk for row in self.follow(branches[0]['url'])['entries']},
                         {legacy.pk})
        self.assertEqual(report['unapproved_total'], pending.amount)
        manager = self.user('zero-slot-manager', 'manager', self.branch)
        scoped = self.report(user=manager)
        scoped_branches = {row['name']: row for row in scoped['external_revenue']['card_branches']}
        self.assertEqual(scoped_branches['پونک']['total'], 0)
        self.assertEqual(self.follow(scoped_branches['پونک']['url'], user=manager)['ledger']['total_count'], 0)

    def test_bank_transfer_is_not_a_fixed_slot_but_real_receipts_remain_visible(self):
        empty = self.report()
        self.assertNotIn('Bank Transfer', [row['code'] for row in empty['payment_card_rows']])
        self.assertNotIn('TRANSFER', [row['code'] for row in empty['payment_card_rows']])
        known = self.receipt('20', 'CC S')
        wire = self.receipt('12', 'Bank Transfer')
        legacy = self.receipt('5', 'TRANSFER')
        report = self.report()
        rows = report['payment_card_rows']
        codes = [row['code'] for row in rows]
        by_code = {row['code']: row for row in rows}
        self.assertLess(codes.index('CC D'), codes.index('Bank Transfer'))
        self.assertLess(codes.index('Bank Transfer'), codes.index('LINK'))
        self.assertLess(codes.index('TRANSFER'), codes.index('LINK'))
        self.assertEqual(by_code['Bank Transfer']['label'], 'CC · حواله با مقصد نامشخص')
        self.assertTrue(by_code['Bank Transfer']['is_unresolved'])
        self.assertEqual(sum(row['total'] for row in rows), report['total'])
        for code, receipt in [('CC S', known), ('Bank Transfer', wire), ('TRANSFER', legacy)]:
            self.assertEqual({row.pk for row in self.follow(by_code[code]['url'])['entries']},
                             {receipt.pk})
