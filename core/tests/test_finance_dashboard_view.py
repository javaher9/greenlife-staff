"""The rendered dashboard must use the same period and access scope as its data."""
from datetime import datetime, time
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from core.jalali import parse_jalali
from core.models import Branch, EmployeeProfile, FinancialTransaction


class FinanceDashboardViewTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name="نیاوران")
        self.other_branch = Branch.objects.create(name="پونک")
        self.admin = self.user("finance-view-admin", "admin", self.branch)
        self.client.force_login(self.admin)

    def user(self, username, role, branch=None):
        user = User.objects.create_user(username)
        EmployeeProfile.objects.update_or_create(
            user=user, defaults={"role": role, "branch": branch, "is_active": True},
        )
        return User.objects.get(pk=user.pk)

    def receipt(self, jalali_day, amount, **fields):
        values = {
            "source": "manual", "branch": self.branch,
            "review_status": "approved", "entry_type": "inc",
            "occurred_at": timezone.make_aware(
                datetime.combine(parse_jalali(jalali_day), time(13)),
            ),
            "amount": Decimal(amount), "payment_method": "Pos S",
        }
        values.update(fields)
        return FinancialTransaction.objects.create(**values)

    def test_rendered_comparison_and_narrative_use_the_selected_scope(self):
        self.receipt("1405/09/05", "10000000")
        self.receipt("1405/08/05", "5000000")
        self.receipt("1405/09/05", "90000000", branch=self.other_branch)
        with patch(
            "core.ai.analyze_finance_dashboard",
            side_effect=AssertionError("Dashboard must not request an unrelated monthly AI report"),
        ):
            response = self.client.get("/finance/", {
                "date": "۱۴۰۵/۰۹/۱۱", "period": "custom",
                "start_date": "1405/09/01", "end_date": "1405/09/11",
                "branch": self.branch.pk, "compare": "custom",
                "compare_start": "1405/08/01", "compare_end": "1405/08/11",
                "ledger": "approved",
            })
        self.assertEqual(response.status_code, 200)
        report = response.context["finance_report"]
        self.assertTrue(report["scope_valid"])
        self.assertEqual(report["total"], Decimal("10000000"))
        self.assertEqual(report["comparison"]["total"], Decimal("5000000"))
        self.assertEqual(report["ledger"]["total_count"], 1)
        self.assertContains(response, report["narrative"])
        self.assertEqual(FinancialTransaction.objects.count(), 3)

    def test_call_center_deposit_without_appointment_has_channel_label_and_reconciles(self):
        deposit = self.receipt("1405/09/11", "3000000", branch=None,
                               person_name="بیعانه نمونه بدون نوبت", sale_origin="afsariyeh",
                               raw_data={"payment_kind":"call_center_deposit"})
        linked = self.receipt("1405/09/11", "2000000", branch=self.branch,
                              person_name="بیعانه نمونه با نوبت", sale_origin="afsariyeh",
                              raw_data={"payment_kind":"call_center_deposit"})
        normal = self.receipt("1405/09/11", "10000000", person_name="فروش نمونه مرکز")
        unknown = self.receipt("1405/09/11", "2000000", branch=None, person_name="فروش نامشخص نمونه")
        pending = self.receipt("1405/09/11", "1000000", branch=None, person_name="بیعانه منتظر نمونه",
                               review_status="pending", sale_origin="afsariyeh",
                               raw_data={"payment_kind":"call_center_deposit"})
        page = self.client.get("/finance/", {"date":"1405/09/11"})
        self.assertEqual(page.status_code, 200)
        # Check the semantic name/branch pairs in the same actual ledger row,
        # not bare <td> markup (responsive cells include explicit labels).
        from html.parser import HTMLParser
        class LedgerRows(HTMLParser):
            def __init__(self):
                super().__init__();self.row={};self.label=None;self.pairs={}
            def handle_starttag(self,tag,attrs):
                if tag=='tr':self.row={}
                if tag=='td':
                    self.label=dict(attrs).get('data-ledger-label')
                    if self.label:self.row[self.label]=''
            def handle_data(self,data):
                if self.label:self.row[self.label]+=data
            def handle_endtag(self,tag):
                if tag=='td':self.label=None
                if tag=='tr' and 'نام' in self.row and 'شعبه' in self.row:
                    self.pairs[self.row['نام'].strip()]=self.row['شعبه'].strip()
        cells=LedgerRows();cells.feed(page.content.decode())
        for item in (deposit, linked, pending):
            self.assertEqual(cells.pairs[item.person_name],'کال‌سنتر')
        self.assertEqual(cells.pairs[normal.person_name],'نیاوران')
        self.assertEqual(cells.pairs[unknown.person_name],'—')
        report = page.context["finance_report"]
        self.assertEqual(report["total"], Decimal("17000000"))
        channel = next(row for row in report["branch_rows"] if row["label"] == "افسریه")
        self.assertEqual(channel["total"], Decimal("5000000"))
        scoped = self.client.get("/finance/", {"date":"1405/09/11", "branch":"afsariyeh"})
        self.assertEqual(scoped.context["finance_report"]["total"], Decimal("5000000"))
        self.assertEqual(scoped.context["finance_report"]["pending_total"], Decimal("1000000"))
        deposit.refresh_from_db(); linked.refresh_from_db(); normal.refresh_from_db(); unknown.refresh_from_db(); pending.refresh_from_db()
        self.assertIsNone(deposit.branch_id)
        self.assertEqual(linked.branch_id, self.branch.pk)
        self.assertEqual(deposit.amount, Decimal("3000000"))
        self.assertEqual(deposit.review_status, "approved")
        self.assertEqual(pending.review_status, "pending")

    def test_sales_funnel_separates_activity_counts_from_receipt_values(self):
        self.receipt("1405/09/11", "1550000000", sale_reason="device_package")
        self.receipt("1405/09/11", "50000000", review_status="pending")
        response = self.client.get("/finance/", {"date": "1405/09/11"})
        self.assertTemplateUsed(response, "core/_finance_sales_funnel.html")
        self.assertContains(response, 'class="finance-funnel-stage"', count=3)
        self.assertContains(response, """
            <tr><th scope="row">وصول تأییدشده</th><td><bdi>1</bdi></td>
            <td class="finance-funnel-amount"><bdi>155</bdi></td></tr>
        """, html=True)

        filtered = self.client.get("/finance/", {
            "date": "1405/09/11", "service": "device_package",
        })
        self.assertContains(filtered, "قیف فروش")
        self.assertNotContains(filtered, 'class="finance-funnel-stage"')
        self.assertContains(filtered, "مبنای قابل مقایسه‌ای ندارد")

    def test_invalid_anchor_never_displays_today_as_the_requested_report(self):
        FinancialTransaction.objects.create(
            source="manual", branch=self.branch, review_status="approved",
            entry_type="inc", amount=Decimal("80000000"), occurred_at=timezone.now(),
        )
        response = self.client.get("/finance/", {"date": "1405/13/01"})
        self.assertEqual(response.status_code, 200)
        report = response.context["finance_report"]
        self.assertFalse(report["scope_valid"])
        self.assertTrue(report["errors"])
        self.assertEqual(report["total"], Decimal("0"))
        self.assertEqual(report["ledger"]["total_count"], 0)

    def test_branch_manager_cannot_select_another_branch(self):
        self.receipt("1405/09/11", "10000000")
        self.receipt("1405/09/11", "90000000", branch=self.other_branch)
        manager = self.user("finance-view-manager", "manager", self.branch)
        self.client.force_login(manager)
        response = self.client.get("/finance/", {
            "date": "1405/09/11", "branch": self.other_branch.pk,
        })
        self.assertEqual(response.status_code, 200)
        report = response.context["finance_report"]
        self.assertEqual(report["total"], Decimal("10000000"))
        self.assertEqual({row.branch_id for row in report["entries"]}, {self.branch.pk})

    def test_skin_care_banner_uses_the_same_date_and_branch_filters(self):
        self.receipt("1405/09/11", "20000000", sale_reason="skin_care")
        self.receipt("1405/09/10", "70000000", sale_reason="skin_care")
        self.receipt("1405/09/11", "90000000", sale_reason="skin_care", branch=self.other_branch)
        response = self.client.get("/finance/", {
            "date": "1405/09/11", "branch": self.branch.pk,
        })
        self.assertEqual(response.status_code, 200)
        report = response.context["finance_report"]
        self.assertEqual(report["skin_care_total"], Decimal("20000000"))
        self.assertEqual(response.context["skin_care_month_rial"], report["skin_care_total"])

    def test_motion_rings_use_approved_shares_not_relative_bar_widths(self):
        self.receipt("1405/09/11", "10000000")
        self.receipt("1405/09/11", "20000000", branch=self.other_branch)
        self.receipt("1405/09/11", "30000000", review_status="pending")
        response = self.client.get("/finance/", {"date": "1405/09/11"})
        self.assertContains(response, 'class="fin-arc"', count=2)
        self.assertContains(response, 'stroke-dasharray="33.3 100"')
        self.assertContains(response, 'stroke-dasharray="66.7 100"')
        self.assertContains(response, 'data-finance-value="approved_amount">3</b>')
        self.assertContains(response, 'data-finance-value="unapproved_amount">3</b>')

    def test_empty_motion_view_keeps_zero_slots_and_no_filled_arcs(self):
        response = self.client.get("/finance/", {"date": "1405/09/11"})
        self.assertContains(response, 'class="fin-share"', count=4)
        self.assertNotContains(response, 'class="fin-arc"')
        self.assertContains(response, 'data-finance-value="average_amount">—</b>')
        self.assertContains(response, 'id="finance-motion"')
        self.assertContains(response, 'class="fin-medal"', count=4)
