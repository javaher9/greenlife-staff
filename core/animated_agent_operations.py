"""Read-only, branch-scoped clinic queues and recorded handoffs for the executive room."""
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db.models import Count, Min, Q
from django.utils import timezone

from .animated_presence import CLINIC_STAFF_ROLES, clinic_staff_presence
from .appointment_views import _clinic_branches
from .models import BodyAnalysisRecord, Branch, ConsultationPlan, EmployeeProfile, VisitAppointment


TEHRAN = ZoneInfo('Asia/Tehran')
CLINIC_STAGES = (
    ('booked', 'منشی', 'منتظر پذیرش', 'وقت‌های امروز که زمانشان رسیده و منشی هنوز ورود را ثبت نکرده است.'),
    ('scan', 'اسکن و تحلیل', 'منتظر اسکن', 'منشی ورود را ثبت کرده و هنوز برای این نوبت حضوری اسکن ثبت نشده است.'),
    ('doctor', 'پزشک', 'منتظر پزشک', 'مراجعهٔ حضوری پس از ثبت اسکن، یا مراجعهٔ آنلاین پس از پذیرش منشی، در صف پزشک است.'),
    ('consultant', 'مشاور', 'منتظر مشاور', 'پزشک ویزیت را تمام کرده و پرونده را به مشاور تحویل داده است.'),
    ('payment', 'منشی و تسویه', 'منتظر تسویه', 'مشاور پرونده را برای تسویه و هماهنگی نوبت بعد به منشی برگردانده است.'),
)


def visible_branches(request):
    branches = Branch.objects.all()
    country = getattr(request, 'country_scope', None)
    if country and getattr(request, 'country_scope_code', '') != 'ALL':
        market = Q(country=country)
        if country.code == 'IR':
            market |= Q(country__isnull=True)
        branches = branches.filter(market)
    if not (request.user.is_superuser or request.user.profile.role == 'admin'):
        branches = branches.filter(pk=request.user.profile.branch_id)
    return branches


def appointment_bucket(status, stage, mode, has_scan):
    if status in ('no_show', 'cancelled'):
        return None
    if stage == 'closed' or (status == 'completed' and stage == 'doctor'):
        return 'closed'
    if status == 'booked':
        return 'booked'
    if status not in ('arrived', 'completed'):
        return None
    if stage in ('consultant', 'payment'):
        return stage
    if stage == 'doctor':
        return 'scan' if mode == 'in_person' and not has_scan else 'doctor'
    return None


def clinic_staff_and_daya(branch_ids, today, now):
    """Count observed today actions separately from current attendance."""
    start = datetime.combine(today, time.min, tzinfo=TEHRAN)
    completed = VisitAppointment.objects.filter(
        branch_id__in=branch_ids, doctor_completed_at__gte=start, doctor_completed_at__lte=now,
    ).exclude(status__in=('no_show', 'cancelled'))
    daya = {
        row['branch_id']: {
            'total': row['total'], 'recorded': row['recorded'],
            'pending': row['total'] - row['recorded'],
        }
        for row in completed.order_by().values('branch_id').annotate(
            total=Count('pk'), recorded=Count('daya_review', filter=Q(daya_review__reviewed_at__lte=now)),
        )
    }
    actions = defaultdict(Counter)
    for row in completed.exclude(doctor_completed_by_id=None).order_by().values(
        'branch_id', 'doctor_completed_by_id',
    ).annotate(total=Count('pk')):
        actions[row['branch_id'], 'doctor'][row['doctor_completed_by_id']] = row['total']
    for row in ConsultationPlan.objects.filter(
        appointment__branch_id__in=branch_ids, finalized_at__gte=start, finalized_at__lte=now,
    ).exclude(consultant_id=None).exclude(
        appointment__status__in=('no_show', 'cancelled'),
    ).order_by().values('appointment__branch_id', 'consultant_id').annotate(total=Count('pk')):
        actions[row['appointment__branch_id'], 'consultant'][row['consultant_id']] = row['total']

    present = clinic_staff_presence(branch_ids, now)
    ids = set().union(*present.values(), *[set(totals) for totals in actions.values()])
    directory = list(EmployeeProfile.objects.filter(
        user_id__in=ids, role__in=CLINIC_STAFF_ROLES, is_active=True, user__is_active=True,
    ).select_related('user').order_by('role', 'user__last_name', 'user__first_name', 'pk'))
    staff = {}
    for branch_id in branch_ids:
        branch_present = present.get(branch_id, set())
        staff[branch_id] = [
            dict(
                name=person.user.get_full_name() or person.user.username, role=person.get_role_display(),
                present=person.user_id in branch_present,
                actions=actions[branch_id, person.role].get(person.user_id, 0) if person.role != 'receptionist' else None,
                action_label={'doctor': 'ویزیت تکمیل‌شده', 'consultant': 'پکیج نهایی‌شده'}.get(person.role),
            )
            for person in directory
            if person.user_id in branch_present or person.user_id in actions[branch_id, person.role]
        ]
    return staff, daya


def clinic_snapshot(request, now):
    local = timezone.localtime(now, TEHRAN)
    today = local.date()
    selected = dict(_clinic_branches().filter(pk__in=visible_branches(request)).values_list('pk', 'name'))
    visits = list(VisitAppointment.objects.filter(
        branch_id__in=selected, appointment_date=today,
    ).order_by().values('pk', 'branch_id', 'status', 'care_stage', 'appointment_time', 'visit_mode',
                        'reception_arrived_at', 'doctor_completed_at', 'consultation_plan__sent_to_reception_at'))
    scanned = dict(BodyAnalysisRecord.objects.filter(
        measurements__scan_appointment_id__in=[v['pk'] for v in visits if v['visit_mode'] == 'in_person'],
        recorded_at__lte=now,
    ).order_by().values('measurements__scan_appointment_id').annotate(first=Min('recorded_at'))
        .values_list('measurements__scan_appointment_id', 'first'))
    previous_no_shows = dict(VisitAppointment.objects.filter(
        branch_id__in=selected, status='no_show', appointment_date__gte=today - timedelta(days=7),
        appointment_date__lt=today,
    ).order_by().values('branch_id').annotate(total=Count('pk')).values_list('branch_id', 'total'))
    queues = Counter()
    events = defaultdict(Counter)
    latest = {}

    def record(branch_id, source, target, at):
        if at is None or at > now or timezone.localdate(at, TEHRAN) != today:
            return
        key = (branch_id, target)
        if key not in latest or latest[key] < at:
            latest[key] = at
        # A returning tablet should see the current queue, not replay a whole shift.
        if now - at <= timedelta(minutes=2):
            events[branch_id][(at, source, target)] += 1

    for visit in visits:
        branch = visit['branch_id']
        status = visit['status']
        if status == 'no_show':
            queues[branch, 'no_show'] += 1
        if status in ('no_show', 'cancelled'):
            continue
        scan = scanned.get(visit['pk'])
        station = appointment_bucket(status, visit['care_stage'], visit['visit_mode'], scan is not None)
        if station and (station != 'booked' or visit['appointment_time'] <= local.time()):
            queues[branch, station] += 1
        if status != 'booked':
            in_person = visit['visit_mode'] == 'in_person'
            record(branch, 'booked', 'scan' if in_person else 'doctor', visit['reception_arrived_at'])
            if in_person:
                record(branch, 'scan', 'doctor', scan)
            record(branch, 'doctor', 'consultant', visit['doctor_completed_at'])
            record(branch, 'consultant', 'payment', visit['consultation_plan__sent_to_reception_at'])

    staff, daya = clinic_staff_and_daya(selected, today, now)
    branches = []
    for pk, name in selected.items():
        stages = []
        for key, label, _, _ in CLINIC_STAGES:
            timestamp = latest.get((pk, key))
            stages.append(dict(key=key, label=label, count=queues[pk, key],
                               last_transfer=timestamp.isoformat() if timestamp else None))
        branches.append(dict(id=pk, name=name, stages=stages, closed=queues[pk, 'closed'],
                             staff=staff[pk], daya=daya.get(pk, dict(total=0, recorded=0, pending=0)),
                             no_shows_today=queues[pk, 'no_show'], no_shows_previous_week=previous_no_shows.get(pk, 0),
                             events=[dict(at=at.isoformat(), source=src, target=dst, count=count)
                                     for (at, src, dst), count in sorted(events[pk].items())]))
    return dict(available=bool(selected), observed_at=now.isoformat(), date=today.isoformat(), branches=branches,
                stations=[dict(key=k, label=l, unit=u, detail=d) for k, l, u, d in CLINIC_STAGES])
