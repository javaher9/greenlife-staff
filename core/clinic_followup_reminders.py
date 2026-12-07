"""One internal reminder per eligible visit milestone; never sends patient messages."""
from collections import defaultdict
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Case, IntegerField, Value, When
from django.utils import timezone

from .clinic_followup_models import ClinicFollowupReminderEvent, ClinicFollowupReminderPreference
from .models import ConsultationPlan, EmployeeProfile, StaffNotification, VisitAppointment, lead_phone_variants

TEHRAN = ZoneInfo("Asia/Tehran")
FIELDS = ("pk", "phone", "latest_clinic_visit_id", "last_clinic_at", "clinic_branch_id", "clinic_consultant_id")
PHASES = ("due", "overdue")


def reminder_profile(user):
    profile = getattr(user, "profile", None)
    return profile if (user.is_active and profile and profile.is_active
                       and profile.role == "consultant" and profile.branch_id) else None


@transaction.atomic
def set_opt_out(user, value):
    account = User.objects.select_for_update().get(pk=user.pk)
    profile = EmployeeProfile.objects.select_for_update().filter(user=account).first()
    if not (account.is_active and profile and profile.is_active and profile.role == "consultant" and profile.branch_id):
        raise PermissionDenied()
    ClinicFollowupReminderPreference.objects.update_or_create(consultant=account, defaults={"opted_out": value})


def _latest_rows(now, consultant_id=None):
    from .me_members_views import clinical_followup_q, members
    cutoff = timezone.localdate(now, TEHRAN) - timedelta(days=14)
    rows = members().filter(clinical_followup_q(now), last_clinic_at__date__lte=cutoff)
    return rows if consultant_id is None else rows.filter(clinic_consultant_id=consultant_id)


def _has_booking(row, today):
    return VisitAppointment.objects.filter(
        phone__in=lead_phone_variants(row["phone"]), branch_id=row["clinic_branch_id"],
        appointment_date=today, status="booked",
    ).exists()


def _phase(row, today):
    due = timezone.localdate(row["last_clinic_at"], TEHRAN) + timedelta(days=14)
    return due, "due" if due == today else "overdue"


def consultant_counts(user, now=None):
    """Read-only assigned workload counts; muting notifications doesn't hide the queue."""
    counts = dict.fromkeys(PHASES, 0)
    if not reminder_profile(user):
        return counts
    now = now or timezone.now()
    with timezone.override(TEHRAN):
        today = timezone.localdate(now, TEHRAN)
        for row in _latest_rows(now, user.pk).values(*FIELDS).iterator():
            if not _has_booking(row, today):
                counts[_phase(row, today)[1]] += 1
    return counts


def _eligible_for_dispatch(row, today):
    account_id = row["clinic_consultant_id"]
    if not account_id or _has_booking(row, today):
        return False
    return not ClinicFollowupReminderPreference.objects.filter(consultant_id=account_id, opted_out=True).exists()


def _key(row, today):
    due, phase = _phase(row, today)
    return {"source_visit_id": row["latest_clinic_visit_id"], "due_on": due, "phase": phase}


def _locked_current_row(candidate, now):
    visit_id = candidate["latest_clinic_visit_id"]
    visit = VisitAppointment.objects.select_for_update().filter(pk=visit_id).first()
    if not visit:
        return None
    plan = ConsultationPlan.objects.select_for_update().filter(appointment_id=visit_id).first()
    if not plan or not plan.consultant_id:
        return None
    account_id = plan.consultant_id
    account = User.objects.select_for_update().filter(pk=account_id, is_active=True).first()
    if not account or not EmployeeProfile.objects.select_for_update().filter(
        user_id=account_id, role="consultant", is_active=True, branch_id=visit.branch_id,
    ).first():
        return None
    return _latest_rows(now, account_id).filter(pk=candidate["pk"], latest_clinic_visit_id=visit_id).values(*FIELDS).first()


def run_reminders(*, now=None, apply=False, limit=100):
    """Dispatch or preview internal reminders; return aggregate counts only."""
    if apply and not settings.CLINIC_FOLLOWUP_REMINDERS_ENABLED:
        raise PermissionDenied("Internal clinic follow-up reminder dispatch is disabled.")
    now = now or timezone.now()
    counts = dict.fromkeys(PHASES, 0)
    eligible = dict.fromkeys(PHASES, 0)
    pending = defaultdict(list)
    with timezone.override(TEHRAN), transaction.atomic():
        today = timezone.localdate(now, TEHRAN)
        cutoff = today - timedelta(days=14)
        rows = _latest_rows(now).annotate(
            reminder_priority=Case(
                When(last_clinic_at__date=cutoff, then=Value(0)),
                default=Value(1), output_field=IntegerField(),
            ),
        ).order_by("reminder_priority", "latest_clinic_visit_id", "pk").values(*FIELDS)
        for candidate in rows.iterator():
            if apply and sum(counts.values()) >= limit:
                break
            row = _locked_current_row(candidate, now) if apply else candidate
            if not row or not _eligible_for_dispatch(row, today):
                continue
            key = _key(row, today)
            phase = key["phase"]
            if not apply:
                if not ClinicFollowupReminderEvent.objects.filter(**key).exists():
                    eligible[phase] += 1
                    if sum(counts.values()) < limit:
                        counts[phase] += 1
                continue
            event, created = ClinicFollowupReminderEvent.objects.get_or_create(
                **key, defaults={"consultant_id": row["clinic_consultant_id"]},
            )
            if created:
                counts[phase] += 1
                pending[(event.consultant_id, phase)].append(event.pk)
        for (consultant_id, phase), events in pending.items():
            title = "پیگیری ویزیت امروز" if phase == "due" else "پیگیری ویزیت عقب‌افتاده"
            notification = StaffNotification.objects.create(
                user_id=consultant_id,
                title=title,
                message=f"{len(events)} پروندهٔ فعال در صف پیگیری شماست.",
                notification_type=f"clinic_followup_{phase}",
                related_date=today,
            )
            ClinicFollowupReminderEvent.objects.filter(pk__in=events).update(notification=notification)
    return counts if apply else {"eligible": eligible, "capped": counts}
