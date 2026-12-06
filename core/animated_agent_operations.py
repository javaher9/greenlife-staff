"""Read-only, role-scoped dashboard counters. No patient fields leave this module."""
from collections import Counter
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db.models import Count
from django.utils import timezone

from .models import BodyAnalysisRecord, Branch, VisitAppointment


CLINIC_STAGES = (
    ("booked", "نوبت باز"),
    ("scan", "پذیرش‌شده، اسکن ندارد"),
    ("doctor", "صف پزشک"),
    ("consultant", "صف مشاور"),
    ("payment", "در انتظار پرداخت"),
    ("closed", "تکمیل‌شده"),
)


def appointment_bucket(status, stage, mode, has_scan):
    if status in ("no_show", "cancelled"):
        return None
    if stage == "closed" or (status == "completed" and stage == "doctor"):
        return "closed"
    if status == "booked":
        return "booked"
    if status not in ("arrived", "completed"):
        return None
    if stage in ("consultant", "payment"):
        return stage
    if stage == "doctor":
        return "scan" if mode == "in_person" and not has_scan else "doctor"
    return None


def clinic_snapshot(user, now):
    profile = user.profile
    branches = Branch.objects.filter(is_active=True)
    if not (user.is_superuser or profile.role == "admin"):
        if not profile.branch_id:
            return {"available": False, "branches": []}
        branches = branches.filter(pk=profile.branch_id)
    selected = list(branches.order_by("name").values_list("pk", "name"))
    if not selected:
        return {"available": False, "branches": []}
    today = timezone.localtime(now, ZoneInfo("Asia/Tehran")).date()
    appointments = list(
        VisitAppointment.objects.filter(
            branch_id__in=[pk for pk, _ in selected], appointment_date=today
        ).order_by().values_list("pk", "branch_id", "status", "care_stage", "visit_mode")
    )
    scan_ids = [pk for pk, _, status, stage, mode in appointments
                if status == "arrived" and stage == "doctor" and mode == "in_person"]
    scanned = set(
        BodyAnalysisRecord.objects.filter(measurements__scan_appointment_id__in=scan_ids)
        .order_by().values_list("measurements__scan_appointment_id", flat=True)
    ) if scan_ids else set()
    previous_no_shows = dict(
        VisitAppointment.objects.filter(
            branch_id__in=[pk for pk, _ in selected], status='no_show',
            appointment_date__gte=today - timedelta(days=7), appointment_date__lt=today,
        ).order_by().values('branch_id').annotate(total=Count('pk')).values_list('branch_id', 'total')
    )
    totals = Counter()
    today_no_shows = Counter()
    for pk, branch, status, stage, mode in appointments:
        if status == 'no_show':
            today_no_shows[branch] += 1
        bucket = appointment_bucket(status, stage, mode, pk in scanned)
        if bucket:
            totals[(branch, bucket)] += 1
    return {"available": True, "branches": [
        {"name": name, "no_shows_today": today_no_shows[pk],
         "no_shows_previous_week": previous_no_shows.get(pk, 0), "stages": [{"key": stage, "label": label, "count": totals[(pk, stage)]}
                                    for stage, label in CLINIC_STAGES]}
        for pk, name in selected
    ]}
