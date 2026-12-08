"""Read-only aggregates for the call-center groups workspace."""

from datetime import datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import CharField, Count, Exists, F, OuterRef, Q, Sum
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast
from django.utils import timezone

from .models import (
    CallCenterLeadGroup, FinancialTransaction, LeadCallSession, LeadFollowUpLog, ReferralLead,
    VisitAppointment,
)

TEHRAN = ZoneInfo("Asia/Tehran")
VALID_BOOKING_STATUSES = ("booked", "arrived", "completed")
CONTACT_RESULTS = tuple(code for code, _label in ReferralLead.CONTACT_RESULT)
CLOSED_STATUSES = ("visited", "won", "lost")
CLOSED_RESULTS = ("won", "sale_lost", "not_interested", "wrong_number")
RIAL_PER_MILLION_TOMAN = Decimal("10000000")


def can_view_group_collections(user):
    profile = getattr(user, "profile", None)
    return bool(
        user.is_authenticated and user.is_active
        and (profile is None or (profile.is_active and profile.role != "call_center"))
        and (user.username or "").strip().lower() in settings.EXECUTIVE_USERNAMES
    )


def _verified_collections(*, start, now):
    """Gross approved Iranian receipts, attributed to current lead membership.

    Ignore unattached deposits, imported shadow rows, foreign cash and income
    without an exact lead/appointment/branch join. Cancelled rows are excluded;
    unlinked refund expenses cannot be attributed by this report.
    """
    return (
        FinancialTransaction.objects.filter(
            source="manual", entry_type="inc", review_status="approved",
            amount__gt=0, occurred_at__lte=now, cash_currency__in=("", "IRR"),
            branch_id=F("appointment__branch_id"),
            branch__country__code="IR", branch__country__currency_code="IRR",
            appointment__lead__country_id=F("branch__country_id"),
            appointment__lead__group_id__isnull=False,
        )
        .alias(
            deposit_lead=Cast(KeyTextTransform("lead_id", "raw_data"), CharField()),
            deposit_appointment=Cast(KeyTextTransform("appointment_id", "raw_data"), CharField()),
        )
        .filter(
            ~Q(raw_data__payment_kind="call_center_deposit")
            | Q(raw_data__payment_kind__isnull=True)
            | Q(
                raw_data__country_code="IR",
                deposit_lead=Cast("appointment__lead_id", CharField()),
                deposit_appointment=Cast("appointment_id", CharField()),
            )
        )
        .order_by().values("appointment__lead__group_id")
        .annotate(
            total_rial=Sum("amount"),
            today_rial=Sum("amount", filter=Q(occurred_at__gte=start)),
        )
    )


def build_group_report(*, show_collections=False, now=None, iran_only=False):
    now = now if now is not None else timezone.now()
    local_now = timezone.localtime(now, TEHRAN)
    today = local_now.date()
    start = datetime.combine(today, time.min, tzinfo=TEHRAN)
    today_window = {"created_at__gte": start, "created_at__lte": now}

    valid_bookings = VisitAppointment.objects.filter(
        lead_id=OuterRef("pk"), status__in=VALID_BOOKING_STATUSES,
    )
    if iran_only:
        valid_bookings = valid_bookings.filter(branch__country__code="IR")
    final_calls = LeadCallSession.objects.filter(lead_id=OuterRef("pk"), state="final")
    contact_logs = LeadFollowUpLog.objects.filter(
        lead_id=OuterRef("pk"), result__in=CONTACT_RESULTS,
    )
    open_without_booking = (
        Q(has_booking=False)
        & ~Q(status__in=CLOSED_STATUSES)
        & ~Q(contact_result__in=CLOSED_RESULTS)
        & ~Q(call_profile__do_not_contact=True)
    )
    overdue = Q(next_follow_up__lt=today) | Q(
        next_follow_up=today, next_follow_up_time__lt=local_now.time(),
    )
    cohort = Q(**today_window)
    groups = list(CallCenterLeadGroup.objects.order_by("-is_default", "name", "id"))
    leads = ReferralLead.objects.filter(group_id__isnull=False)
    if iran_only:
        leads = leads.filter(country__code="IR")
    stats = {
        row["group_id"]: row
        for row in leads
        .alias(
            has_booking=Exists(valid_bookings),
            has_today_booking=Exists(valid_bookings.filter(**today_window)),
            has_today_contact=Exists(contact_logs.filter(**today_window)) | Exists(final_calls.filter(**today_window)),
        )
        .order_by().values("group_id")
        .annotate(
            lead_count=Count("pk"),
            contacted_count=Count("pk", filter=(
                Q(contact_result__in=CONTACT_RESULTS) | Q(status="contacted")
                | Exists(contact_logs) | Exists(final_calls)
            )),
            waiting_count=Count("pk", filter=open_without_booking & (
                Q(status="new") | Q(contact_result__in=("follow_up", "no_answer"))
                | Q(next_follow_up__isnull=False)
            )),
            booked_count=Count("pk", filter=Q(has_booking=True)),
            overdue_count=Count("pk", filter=open_without_booking & overdue),
            new_today=Count("pk", filter=cohort),
            contacts_today=Count("pk", filter=cohort & Q(has_today_contact=True)),
            bookings_today=Count("pk", filter=cohort & Q(has_today_booking=True)),
        )
    }

    pulse = {
        "new_leads": 0, "contacts": 0, "bookings": 0,
        "collected_million": Decimal(0) if show_collections else None,
    }
    collections = {
        row["appointment__lead__group_id"]: row for row in _verified_collections(start=start, now=now)
    } if show_collections else {}
    for group in groups:
        row = stats.get(group.pk, {})
        for field in ("lead_count", "contacted_count", "waiting_count", "booked_count", "overdue_count"):
            setattr(group, field, row.get(field, 0))
        pulse["new_leads"] += row.get("new_today", 0)
        pulse["contacts"] += row.get("contacts_today", 0)
        pulse["bookings"] += row.get("bookings_today", 0)
        if show_collections:
            receipts = collections.get(group.pk, {})
            group.collected_million = (receipts.get("total_rial") or Decimal(0)) / RIAL_PER_MILLION_TOMAN
            pulse["collected_million"] += (receipts.get("today_rial") or Decimal(0)) / RIAL_PER_MILLION_TOMAN

    most_overdue = max(groups, key=lambda group: group.overdue_count, default=None)
    overdue_total = sum(group.overdue_count for group in groups)
    if overdue_total:
        analysis = {
            "message": f"{overdue_total} پیگیری باز از موعد گذشته است.",
            "action": f"از گروه «{most_overdue.name}» شروع کنید؛ {most_overdue.overdue_count} پیگیری عقب‌افتاده دارد.",
        }
    elif any(group.lead_count for group in groups):
        analysis = {
            "message": "در گروه‌ها پیگیری بازِ عقب‌افتاده‌ای ثبت نشده است.",
            "action": "برای مقایسهٔ روند یا تشخیص علت، دادهٔ قابل مقایسه کافی نیست.",
        }
    else:
        analysis = {
            "message": "هنوز دادهٔ کافی برای تحلیل گروه‌ها ثبت نشده است.",
            "action": "بعد از ثبت لید و نتیجهٔ تماس، این بخش قابل استفاده می‌شود.",
        }

    return {
        "groups": groups, "show_group_collections": show_collections,
        "workspace_pulse": pulse, "workspace_analysis": analysis,
    }
