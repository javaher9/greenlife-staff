"""Payment grouping and drilldowns must classify the same stored receipts."""

from decimal import Decimal

from django.db.models import Count, Sum
from django.test import TestCase
from django.utils import timezone

from core.finance_payment_methods import (
    PAYMENT_LABELS,
    canonical_payment_method,
    payment_channel_expression,
    payment_method_q,
)
from core.models import FinancialTransaction


class FinancePaymentAliasTests(TestCase):
    def receipt(self, method, amount='10000000', **extra):
        return FinancialTransaction.objects.create(
            occurred_at=timezone.now(), amount=Decimal(amount),
            payment_method=method, entry_type='inc', review_status='approved',
            **extra,
        )

    def grouped(self):
        return {
            row['channel']: row
            for row in FinancialTransaction.objects.annotate(
                channel=payment_channel_expression(),
            ).values('channel').annotate(total=Sum('amount'), count=Count('pk'))
        }

    def filtered_ids(self, code):
        return set(FinancialTransaction.objects.filter(
            payment_method_q(code),
        ).values_list('pk', flat=True))

    def test_cash_aliases_share_one_total_and_drilldown(self):
        cash = self.receipt('Cash', '820000000')
        persian_cash = self.receipt('نقدی', '80000000')
        other = self.receipt('Pos S', '50000000')

        rows = self.grouped()
        self.assertEqual(set(rows), {'Cash', 'Pos S'})
        self.assertEqual(rows['Cash']['total'], Decimal('900000000'))
        self.assertEqual(rows['Cash']['count'], 2)
        for choice in ('Cash', 'نقدی', 'نقد', ' نقدي '):
            with self.subTest(choice=choice):
                self.assertEqual(self.filtered_ids(choice), {cash.pk, persian_cash.pk})
        self.assertNotIn(other.pk, self.filtered_ids('Cash'))

    def test_qualified_persian_and_english_aliases_match_in_python_and_sql(self):
        examples = (
            ('\t POS\u00a0—\u202fS \n', 'Pos S'),
            ('كارت\u200cخوان ‑ H', 'Pos H'),
            ('پوز\u2009s', 'Pos S'),
            (' pOs_h ', 'Pos H'),
            ('كارت به كارت\u200cP', 'CC P'),
            ('کارت‌به‌کارت–s', 'CC S'),
            (' cc\tG ', 'CC G'),
            ('CC−D', 'CC D'),
            ('نقدي', 'Cash'),
            ('\nنقد\t', 'Cash'),
            ('لينك پرداخت', 'LINK'),
            (' BANK-transfer ', 'Bank Transfer'),
            ('کارت‌به‌کارت / حواله', 'TRANSFER'),
        )
        expected_members = {}
        for raw, expected in examples:
            with self.subTest(method=raw):
                self.assertEqual(canonical_payment_method(raw), expected)
                record = self.receipt(raw)
                expected_members.setdefault(expected, set()).add(record.pk)
                observed = FinancialTransaction.objects.annotate(
                    channel=payment_channel_expression(),
                ).get(pk=record.pk).channel
                self.assertEqual(observed, expected)
        for canonical, ids in expected_members.items():
            self.assertEqual(self.filtered_ids(canonical), ids)

    def test_generic_pos_and_cc_do_not_absorb_qualified_destinations(self):
        pos = self.receipt('کارتخوان')
        pos_alias = self.receipt('پوز')
        pos_s = self.receipt('کارتخوان S')
        pos_h = self.receipt('POS-H')
        cc = self.receipt('کارت به کارت')
        cc_alias = self.receipt('card-to-card')
        cc_s = self.receipt('کارت به کارت S')
        cc_p = self.receipt('CC P')

        self.assertEqual(self.filtered_ids('POS'), {pos.pk, pos_alias.pk})
        self.assertEqual(self.filtered_ids('کارتخوان S'), {pos_s.pk})
        self.assertEqual(self.filtered_ids('Pos H'), {pos_h.pk})
        self.assertEqual(self.filtered_ids('CC'), {cc.pk, cc_alias.pk})
        self.assertEqual(self.filtered_ids('CC-S'), {cc_s.pk})
        self.assertEqual(self.filtered_ids('CC P'), {cc_p.pk})
        self.assertEqual(PAYMENT_LABELS['POS'], 'POS · نوع نامشخص')
        self.assertEqual(PAYMENT_LABELS['CC'], 'CC · مقصد نامشخص')

    def test_model_method_wins_over_stale_snapshots_and_unverified_hints(self):
        unresolved = self.receipt(
            'کارتخوان', raw_data={'payment_method': 'Pos S'},
            receipt_analysis={'selected_destination': 'Pos H'},
            terminal_or_payee='حساب S', destination_card='1234',
        )
        corrected = self.receipt(
            'Pos H', raw_data={'payment_method': 'Pos S'},
            receipt_analysis={'selected_destination': 'Pos S'},
        )
        self.assertEqual(self.filtered_ids('POS'), {unresolved.pk})
        self.assertEqual(self.filtered_ids('Pos H'), {corrected.pk})
        self.assertEqual(self.filtered_ids('Pos S'), set())
        self.assertEqual(set(self.grouped()), {'POS', 'Pos H'})

    def test_bank_transfer_generic_transfer_and_gateway_are_not_inferred(self):
        examples = {
            'TRANSFER': 'TRANSFER',
            'کارت‌به‌کارت / حواله': 'TRANSFER',
            'Bank Transfer': 'Bank Transfer',
            'حواله بانکی': 'Bank Transfer',
            'LINK': 'LINK',
            'لینک پرداخت': 'LINK',
            'درگاه آنلاین': 'درگاه آنلاین',
        }
        expected = {}
        for raw, canonical in examples.items():
            record = self.receipt(raw)
            expected.setdefault(canonical, set()).add(record.pk)
        self.assertEqual(set(self.grouped()), set(expected))
        for canonical, ids in expected.items():
            self.assertEqual(self.filtered_ids(canonical), ids)

    def test_unknown_future_methods_remain_visible_with_exact_membership(self):
        examples = ('FUTURE-POS-NEW', 'future-pos-new', 'کارتخوان X', 'CC X', ' Future Pay ')
        for raw in examples:
            record = self.receipt(raw)
            self.assertEqual(canonical_payment_method(raw), raw)
            self.assertEqual(self.filtered_ids(raw), {record.pk})
        rows = self.grouped()
        self.assertEqual(set(rows), set(examples))
        self.assertEqual(sum(row['total'] for row in rows.values()), Decimal('50000000'))

    def test_blank_and_formatting_only_values_share_the_empty_group(self):
        empty = self.receipt('')
        spaced = self.receipt(' \t\n\u200c ')
        cash = self.receipt('Cash')
        self.assertEqual(canonical_payment_method(None), '')
        self.assertEqual(self.filtered_ids(''), {empty.pk, spaced.pk})
        self.assertEqual(self.grouped()['']['count'], 2)
        self.assertNotIn(cash.pk, self.filtered_ids(''))
