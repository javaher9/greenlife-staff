from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from core.call_center_group_reporting import TEHRAN, build_group_report
from core.models import (
    Branch, CallCenterLeadGroup, Country, EmployeeProfile, FinancialTransaction,
    LeadCallProfile, LeadCallSession, LeadFollowUpLog, ReferralLead,
    ReferralProfile, VisitAppointment,
)


@override_settings(EXECUTIVE_USERNAMES=("report-executive", "report-leader"))
class CallCenterGroupReportingTests(TestCase):
    # 11:30 in Tehran; that day's midnight is 20:30 UTC on the previous day.
    now = datetime(2026, 12, 8, 8, tzinfo=timezone.utc)
    day_start = datetime(2026, 12, 7, 20, 30, tzinfo=timezone.utc)

    def setUp(self):
        self.ir, _ = Country.objects.get_or_create(
            code="IR", defaults={"name_english": "Iran", "name_local": "Iran", "currency_code": "IRR"},
        )
        self.tr, _ = Country.objects.get_or_create(
            code="TR", defaults={"name_english": "Turkey", "name_local": "Turkey", "currency_code": "TRY"},
        )
        self.branch = Branch.objects.create(name="Synthetic Iran", country=self.ir)
        self.other_ir_branch = Branch.objects.create(name="Second synthetic Iran", country=self.ir)
        self.tr_branch = Branch.objects.create(name="Synthetic Turkey", country=self.tr)
        self.executive = User.objects.create_user("report-executive", is_superuser=True)
        self.leader = User.objects.create_user("report-leader")
        EmployeeProfile.objects.update_or_create(user=self.leader, defaults={
            "role": "call_center", "branch": self.branch, "is_active": True,
            "can_manage_call_center_groups": True,
        })
        self.referrer = ReferralProfile.objects.create(user=self.executive, referral_code="TESTGROUP")
        self.group = CallCenterLeadGroup.objects.create(name="Synthetic A")
        self.other_group = CallCenterLeadGroup.objects.create(name="Synthetic B")
        self.serial = 0

    def lead(self, *, at=None, **kwargs):
        self.serial += 1
        defaults = {"group": self.group, "country": self.ir, **kwargs}
        lead = ReferralLead.objects.create(
            referrer=self.referrer, full_name="PRIVATE SYNTHETIC LEAD",
            phone=f"091200{self.serial:05d}", **defaults,
        )
        ReferralLead.objects.filter(pk=lead.pk).update(created_at=at or self.day_start)
        return lead

    def booking(self, lead, hour, *, at=None, status="booked", branch=None):
        appointment = VisitAppointment.objects.create(
            lead=lead, branch=branch or self.branch, full_name=lead.full_name,
            phone=lead.phone, appointment_date=self.now.astimezone(TEHRAN).date() + timedelta(days=1),
            appointment_time=time(hour), status=status,
        )
        VisitAppointment.objects.filter(pk=appointment.pk).update(created_at=at or self.day_start)
        return appointment

    def receipt(self, appointment, **kwargs):
        return FinancialTransaction.objects.create(appointment=appointment, **{
            "branch": self.branch, "source": "manual", "review_status": "approved",
            "amount": 50_000_000, "occurred_at": self.day_start, **kwargs,
        })

    def get_report_page(self, user):
        self.client.force_login(user)
        with patch("core.call_center_group_reporting.timezone.now", return_value=self.now):
            return self.client.get(reverse("call_center_group_create"))

    def test_endpoint_financial_visibility_and_exact_rial_attribution(self):
        lead = self.lead()
        appointment = self.booking(lead, 9)
        self.receipt(appointment)
        # Equal-value legitimate historic receipts both count.
        self.receipt(appointment, occurred_at=self.day_start - timedelta(seconds=1))
        self.receipt(appointment, review_status="pending")
        self.receipt(appointment, review_status="cancelled")
        self.receipt(appointment, review_status="needs_correction")
        self.receipt(appointment, cash_currency="TRY")
        self.receipt(appointment, entry_type="exp")
        self.receipt(appointment, amount=-20_000_000)
        self.receipt(appointment, source="crm")
        self.receipt(appointment, branch=self.other_ir_branch)
        raw_data = {
            "payment_kind": "call_center_deposit", "lead_id": lead.pk,
            "appointment_id": appointment.pk, "country_code": "IR",
        }
        self.receipt(appointment, raw_data=raw_data)
        self.receipt(None, branch=None, raw_data=raw_data)
        self.receipt(appointment, raw_data={**raw_data, "lead_id": lead.pk + 999})
        self.receipt(appointment, raw_data={**raw_data, "appointment_id": appointment.pk + 999})
        mismatch = self.booking(self.lead(country=self.tr), 10)
        self.receipt(mismatch)
        other = self.booking(self.lead(group=self.other_group), 11)
        self.receipt(other, amount=10_000_000)
        tr_appointment = self.booking(self.lead(country=self.tr), 12, branch=self.tr_branch)
        self.receipt(tr_appointment, branch=self.tr_branch)
        response = self.get_report_page(self.executive)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["show_group_collections"])
        groups = {group.pk: group for group in response.context["groups"]}
        self.assertEqual(groups[self.group.pk].collected_million, Decimal(15))
        self.assertEqual(groups[self.other_group.pk].collected_million, Decimal(1))
        self.assertEqual(response.context["workspace_pulse"]["collected_million"], Decimal(11))
        self.assertNotContains(response, lead.full_name)
        self.assertNotContains(response, lead.phone)
        with patch("core.call_center_group_reporting._verified_collections") as collections:
            hidden = self.get_report_page(self.leader)
        self.assertEqual(hidden.status_code, 200)
        self.assertFalse(hidden.context["show_group_collections"])
        self.assertIsNone(hidden.context["workspace_pulse"]["collected_million"])
        self.assertTrue(all(not hasattr(group, "collected_million") for group in hidden.context["groups"]))
        collections.assert_not_called()

    def test_unique_leads_and_exact_open_overdue_rules(self):
        today = self.now.astimezone(TEHRAN).date()
        booked = self.lead(status="contacted", next_follow_up=today - timedelta(days=1))
        self.booking(booked, 9)
        self.booking(booked, 10)
        self.lead(contact_result="no_answer", next_follow_up=today, next_follow_up_time=time(10))
        self.lead(next_follow_up=today, next_follow_up_time=time(12))
        self.lead(next_follow_up=today)
        cancelled = self.lead(next_follow_up=today - timedelta(days=1))
        self.booking(cancelled, 11, status="cancelled")
        self.booking(cancelled, 12, status="no_show")
        self.lead(contact_result="not_interested", next_follow_up=today - timedelta(days=1))
        blocked = self.lead(next_follow_up=today - timedelta(days=1))
        LeadCallProfile.objects.create(lead=blocked, do_not_contact=True)
        self.lead(group=self.other_group)
        response = self.get_report_page(self.leader)
        self.assertEqual(response.status_code, 200)
        result = next(group for group in response.context["groups"] if group.pk == self.group.pk)
        self.assertEqual(
            (result.lead_count, result.contacted_count, result.waiting_count, result.booked_count, result.overdue_count),
            (7, 3, 4, 1, 2),
        )
        self.assertIn(self.group.name, response.context["workspace_analysis"]["action"])

    def test_tehran_today_uses_same_new_lead_cohort_and_real_contact_events(self):
        current = self.lead()
        ancient = self.lead(at=self.day_start - timedelta(seconds=1))
        final_call = self.lead()
        draft_only = self.lead()
        foreign = self.lead(country=self.tr)
        self.lead(group=None)
        for entry in (current, current, ancient):
            log = LeadFollowUpLog.objects.create(lead=entry, action="attempt", result="no_answer")
            LeadFollowUpLog.objects.filter(pk=log.pk).update(created_at=self.day_start)
        draft = LeadCallSession.objects.create(
            lead=draft_only, state="draft", revision=1, data={"outcome": "answered"},
        )
        final = LeadCallSession.objects.create(
            lead=final_call, state="final", revision=1, data={"outcome": "answered"},
        )
        LeadCallSession.objects.filter(pk__in=(draft.pk, final.pk)).update(created_at=self.day_start)
        self.booking(current, 9)
        self.booking(current, 10)
        self.booking(ancient, 11)
        self.booking(draft_only, 12, status="no_show")
        self.booking(foreign, 13, branch=self.tr_branch)
        pulse = build_group_report(now=self.now)["workspace_pulse"]
        self.assertEqual(pulse, {"new_leads": 4, "contacts": 2, "bookings": 2, "collected_million": None})
        exact_iran = build_group_report(now=self.now, iran_only=True)["workspace_pulse"]
        self.assertEqual(exact_iran, {"new_leads": 3, "contacts": 2, "bookings": 1, "collected_million": None})

    def test_approved_gross_follows_current_group_membership_without_netting_unrelated_outflow(self):
        lead = self.lead()
        appointment = self.booking(lead, 9)
        self.receipt(appointment)
        self.receipt(None, amount=30_000_000, entry_type="exp", description="Unlinked synthetic refund")

        def totals():
            response = self.get_report_page(self.executive)
            self.assertEqual(response.status_code, 200)
            return (
                {group.pk: group.collected_million for group in response.context["groups"]},
                response.context["workspace_pulse"]["collected_million"],
            )

        amounts, today = totals()
        self.assertEqual((amounts[self.group.pk], amounts[self.other_group.pk], today), (5, 0, 5))

        ReferralLead.objects.filter(pk=lead.pk).update(group=self.other_group)
        amounts, today = totals()
        self.assertEqual((amounts[self.group.pk], amounts[self.other_group.pk], today), (0, 5, 5))
