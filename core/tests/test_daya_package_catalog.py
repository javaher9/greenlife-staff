from datetime import time

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.call_center_deposit_views import DEPOSIT_MARKER
from core.daya_catalog import DAYA_KIND, DAYA_TITLE, DAYA_UNIT, daya_tariff
from core.models import (
    Branch, ConsultationPlan, ConsultationPlanItem, EmployeeProfile,
    FinancialTransaction, VisitAppointment,
)


class DayaPackageCatalogTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name="Daya test branch")
        self.consultant = User.objects.create_user("daya-consultant")
        EmployeeProfile.objects.update_or_create(
            user=self.consultant, defaults={"role": "consultant", "branch": self.branch},
        )
        self.manager = User.objects.create_superuser("daya-owner", "", "test")
        self.desk = reverse("consultant_sales_outcomes")
        self.catalog = reverse("treatment_catalog_settings")

    def visit(self, minute):
        return VisitAppointment.objects.create(
            branch=self.branch, appointment_date=timezone.localdate(), appointment_time=time(9, minute),
            full_name="Daya test", phone="09000000000", status="arrived", care_stage="consultant",
        )

    def add_daya(self, visit, quantity="1"):
        return self.client.post(self.desk, {
            "appointment_id": visit.pk, "action": "add_item", "kind": DAYA_KIND,
            "quantity": quantity, "title": "wrong title", "unit_price_million": "99",
            "area": "ignored area", "units_per_session": "12",
        })

    def test_daya_catalog_and_quotes_use_per_session_snapshot_without_charging(self):
        tariff = daya_tariff()
        self.assertEqual(tariff.price_toman, 3_000_000)
        self.assertEqual(tariff.unit_label, DAYA_UNIT)

        first = self.visit(0)
        self.client.force_login(self.consultant)
        page = self.client.get(self.desk, {"appointment": first.pk})
        self.assertContains(page, "افزودن دایا به پیشنهاد پکیج")
        self.assertContains(page, "3 میلیون تومان / جلسه")
        self.assertFalse(ConsultationPlanItem.objects.filter(plan__appointment=first, kind=DAYA_KIND).exists())
        self.assertEqual(self.add_daya(first, "2").status_code, 302)
        item = ConsultationPlanItem.objects.get(plan__appointment=first, kind=DAYA_KIND)
        self.assertEqual((item.title, item.area), (DAYA_TITLE, ""))
        self.assertEqual((item.quantity, item.units_per_session, item.unit_price_toman), (2, 1, 3_000_000))
        self.assertEqual(item.line_total_toman, 6_000_000)
        self.add_daya(first, "7")
        self.assertEqual(item.plan.items.filter(kind=DAYA_KIND).count(), 1)
        self.assertFalse(FinancialTransaction.objects.filter(appointment=first).exists())

        self.client.force_login(self.manager)
        settings = self.client.get(self.catalog, {"category": DAYA_KIND})
        self.assertContains(settings, "ویرایش تعرفهٔ هر جلسه دایا")
        self.assertContains(settings, '<bdi dir="ltr">3</bdi> میلیون تومان / جلسه')
        self.client.post(self.catalog, {"action": "daya_tariff", "item_id": tariff.pk, "price_toman": "4"})
        tariff.refresh_from_db()
        self.assertEqual(tariff.price_toman, 4_000_000)
        item.refresh_from_db()
        self.assertEqual(item.unit_price_toman, 3_000_000)

        second = self.visit(15)
        self.client.force_login(self.consultant)
        self.add_daya(second, "1")
        new_item = ConsultationPlanItem.objects.get(plan__appointment=second, kind=DAYA_KIND)
        self.assertEqual(new_item.unit_price_toman, 4_000_000)

    def test_daya_cannot_be_added_to_an_already_recorded_package(self):
        visit = self.visit(0)
        plan = ConsultationPlan.objects.create(
            appointment=visit, consultant=self.consultant, status="partial_paid", final_amount_toman=10_000_000,
        )
        self.client.force_login(self.consultant)
        page = self.client.get(self.desk, {"appointment": visit.pk})
        self.assertNotContains(page, "افزودن دایا به پیشنهاد پکیج")
        self.assertEqual(self.add_daya(visit).status_code, 302)
        plan.refresh_from_db()
        self.assertEqual(plan.final_amount_toman, 10_000_000)
        self.assertFalse(plan.items.filter(kind=DAYA_KIND).exists())
        self.assertFalse(FinancialTransaction.objects.filter(appointment=visit).exists())

    def test_existing_imported_receipt_protects_even_a_daya_draft(self):
        visit = self.visit(0)
        plan = ConsultationPlan.objects.create(
            appointment=visit, consultant=self.consultant, status="draft", final_amount_toman=10_000_000,
        )
        receipt = FinancialTransaction.objects.create(
            appointment=visit, branch=self.branch, occurred_at=timezone.now(),
            source="crm", entry_type="inc", review_status="approved", amount=30_000_000,
        )
        self.client.force_login(self.consultant)
        self.assertNotContains(self.client.get(self.desk, {"appointment": visit.pk}), "افزودن دایا به پیشنهاد پکیج")
        self.assertEqual(self.add_daya(visit).status_code, 302)
        self.assertFalse(plan.items.filter(kind=DAYA_KIND).exists())
        receipt.refresh_from_db()
        self.assertEqual(receipt.amount, 30_000_000)

    def test_unallocated_consultation_deposit_allows_quote_but_allocation_protects_it(self):
        visit = self.visit(0)
        receipt = FinancialTransaction.objects.create(
            appointment=visit, branch=self.branch, occurred_at=timezone.now(),
            source="manual", entry_type="inc", review_status="approved", amount=10_000_000,
            raw_data={"payment_kind": DEPOSIT_MARKER},
        )
        self.client.force_login(self.consultant)
        self.assertContains(self.client.get(self.desk, {"appointment": visit.pk}), "افزودن دایا به پیشنهاد پکیج")
        self.assertEqual(self.add_daya(visit, "2").status_code, 302)
        item = ConsultationPlanItem.objects.get(plan__appointment=visit, kind=DAYA_KIND)
        self.assertEqual(item.line_total_toman, 6_000_000)
        receipt.raw_data = {
            "payment_kind": DEPOSIT_MARKER,
            "service_allocations": [{"item_id": item.pk, "title": item.title, "amount_toman": "1000000"}],
        }
        receipt.save(update_fields=["raw_data"])
        self.client.post(self.desk, {
            "appointment_id": visit.pk, "action": "update_item", "item_id": item.pk,
            "quantity": "3", "unit_price_million": "6", "included": "1",
        })
        item.refresh_from_db()
        receipt.refresh_from_db()
        self.assertEqual((item.quantity, item.unit_price_toman), (2, 3_000_000))
        self.assertEqual(receipt.raw_data["service_allocations"][0]["amount_toman"], "1000000")

    def test_exact_five_dayas_cost_four_and_no_other_quantity_gets_promo(self):
        self.client.force_login(self.consultant)
        for minute, quantity, free, expected in (
            (0, 1, 0, 3_000_000), (15, 5, 1, 12_000_000),
            (30, 6, 0, 18_000_000), (45, 10, 0, 30_000_000),
        ):
            with self.subTest(quantity=quantity):
                visit = self.visit(minute)
                self.assertEqual(self.add_daya(visit, str(quantity)).status_code, 302)
                item = ConsultationPlanItem.objects.get(plan__appointment=visit, kind=DAYA_KIND)
                self.assertEqual((item.quantity, item.complimentary_sessions), (quantity, free))
                self.assertEqual(item.unit_price_toman, 3_000_000)
                self.assertEqual(item.line_total_toman, expected)
                self.assertEqual(item.plan.final_amount_toman, expected)
                self.assertEqual(item.plan.discount_toman, 0)
                self.assertFalse(FinancialTransaction.objects.filter(appointment=visit).exists())
                if free:
                    page = self.client.get(self.desk, {"appointment": visit.pk})
                    self.assertContains(page, "5 جلسه، 4 جلسه قابل پرداخت، 1 جلسه هدیه")

    def test_editing_unpaid_quantity_applies_offer_but_paid_quote_never_changes(self):
        self.client.force_login(self.consultant)
        visit = self.visit(0)
        self.add_daya(visit, "1")
        item = ConsultationPlanItem.objects.get(plan__appointment=visit, kind=DAYA_KIND)
        form = {
            "appointment_id": visit.pk, "action": "update_item", "item_id": item.pk, "included": "1",
        }
        self.client.post(self.desk, dict(form, quantity="5"))
        item.refresh_from_db()
        self.assertEqual((item.complimentary_sessions, item.line_total_toman), (1, 12_000_000))
        self.client.post(self.desk, dict(form, quantity="4"))
        item.refresh_from_db()
        self.assertEqual((item.complimentary_sessions, item.line_total_toman), (0, 12_000_000))

        old_visit = self.visit(15)
        plan = ConsultationPlan.objects.create(
            appointment=old_visit, consultant=self.consultant,
            status="partial_paid", final_amount_toman=15_000_000, subtotal_toman=15_000_000,
        )
        old_line = ConsultationPlanItem.objects.create(
            plan=plan, kind=DAYA_KIND, title=DAYA_TITLE, quantity=5, unit_price_toman=3_000_000,
        )
        self.client.post(self.desk, dict(form, appointment_id=old_visit.pk, item_id=old_line.pk, quantity="5"))
        old_line.refresh_from_db()
        plan.refresh_from_db()
        self.assertEqual((old_line.complimentary_sessions, old_line.line_total_toman), (0, 15_000_000))
        self.assertEqual(plan.final_amount_toman, 15_000_000)

    def test_five_for_four_uses_current_daya_tariff_only_for_new_quotes(self):
        first = self.visit(0)
        second = self.visit(15)
        self.client.force_login(self.consultant)
        self.add_daya(first, "5")
        self.client.force_login(self.manager)
        self.client.post(self.catalog, {"action": "daya_tariff", "item_id": daya_tariff().pk, "price_toman": "4"})
        self.client.force_login(self.consultant)
        self.add_daya(second, "5")
        original = ConsultationPlanItem.objects.get(plan__appointment=first, kind=DAYA_KIND)
        current = ConsultationPlanItem.objects.get(plan__appointment=second, kind=DAYA_KIND)
        self.assertEqual((original.unit_price_toman, original.line_total_toman), (3_000_000, 12_000_000))
        self.assertEqual((current.unit_price_toman, current.line_total_toman), (4_000_000, 16_000_000))
