"""Attendance indicators for the read-only management room."""
from collections import defaultdict

from django.conf import settings
from django.db.models import Count, Q, Value
from django.db.models.functions import Coalesce, Lower, Replace, Trim
from django.utils import timezone

from .country_workspace import scoped_queryset
from .models import Attendance, Branch, EmployeeProfile


def open_attendance(now):
    return Attendance.objects.filter(
        date=timezone.localdate(now), status__in=('present', 'late'),
        check_in__lte=now, check_out__isnull=True,
        user__is_active=True, user__profile__is_active=True,
    )


def _pump_operator_id(request):
    staff = EmployeeProfile.objects.filter(is_active=True, user__is_active=True)
    operator_id = getattr(settings, 'ANIMATED_PUMP_OPERATOR_ID', '')
    if operator_id:
        if not str(operator_id).isascii() or not str(operator_id).isdigit():
            return None
        matches = staff.filter(user_id=operator_id)
    else:
        # A family name can identify a different employee. Require a unique exact
        # match across the directory before applying the viewer's access scope.
        matches = staff.annotate(
            surname=Lower(Replace(Trim('user__last_name'), Value('ي'), Value('ی'))),
        ).filter(surname__in=('نادری', 'naderi'))
    users = list(matches.order_by('pk').values_list('user_id', flat=True)[:2])
    if len(users) != 1:
        return None
    visible = scoped_queryset(request, staff).filter(user_id=users[0])
    profile = request.user.profile
    if not (request.user.is_superuser or profile.role == 'admin'):
        if not profile.branch_id:
            return None
        visible = visible.filter(branch_id=profile.branch_id)
    return users[0] if visible.exists() else None


def pump_presence(request, now):
    operator = _pump_operator_id(request)
    if operator is None:
        return None
    return open_attendance(now).filter(user_id=operator).exists()


def reception_presence(branch_ids, now):
    staff = EmployeeProfile.objects.filter(role='receptionist', is_active=True, user__is_active=True)
    # Count at the check-in location, even for a shift worked away from home.
    # Older attendance records without a branch use their assigned branch.
    here = open_attendance(now).filter(user__profile__role='receptionist').exclude(
        check_in_location_status='remote',
    ).filter(Q(branch_id__in=branch_ids) | Q(branch__isnull=True, user__profile__branch_id__in=branch_ids))
    here = here.annotate(location=Coalesce('branch_id', 'user__profile__branch_id')).order_by().values(
        'location',
    ).annotate(number=Count('user_id', distinct=True))
    counts = dict.fromkeys(staff.filter(branch_id__in=branch_ids).values_list('branch_id', flat=True), 0)
    counts.update(here.values_list('location', 'number'))
    return counts


CLINIC_STAFF_ROLES = ('receptionist', 'doctor', 'consultant')


def clinic_staff_presence(branch_ids, now):
    """Return actual local shift presence; no patient, GPS or payroll details."""
    here = (open_attendance(now).filter(
        user__profile__role__in=CLINIC_STAFF_ROLES,
        break_started_at__isnull=True,
        check_in_location_status__in=('verified', 'manual', 'legacy'),
    ).filter(
        Q(branch_id__in=branch_ids) | Q(branch__isnull=True, user__profile__branch_id__in=branch_ids),
    ).annotate(location=Coalesce('branch_id', 'user__profile__branch_id')))
    presence = defaultdict(set)
    for branch_id, user_id in here.values_list('location', 'user_id'):
        presence[branch_id].add(user_id)
    return presence


def finance_presence(request, now, desk_names):
    """Current duty only, independent of receipt dates and ledger filters."""
    profile = request.user.profile
    if not profile.is_active or profile.role not in ('admin', 'manager'):
        return {}

    branches = scoped_queryset(request, Branch.objects.filter(
        is_active=True, name__in=desk_names,
    ))
    if profile.role == 'manager':
        branches = branches.filter(pk=profile.branch_id)
    desks = dict(branches.values_list('pk', 'name'))
    active = scoped_queryset(request, open_attendance(now), 'user__profile__country').filter(
        break_started_at__isnull=True,
        check_in_location_status__in=('verified', 'manual', 'legacy', 'remote'),
    )
    # A desk must be staffed on site. A substitute works at the check-in
    # branch, with the assigned branch used only on older branchless records.
    local = active.filter(user__profile__role='receptionist').exclude(
        check_in_location_status='remote',
    ).annotate(location=Coalesce('branch_id', 'user__profile__branch_id'))
    occupied = set(local.filter(location__in=desks.keys()).values_list('location', flat=True))
    result = {'desks': {name: pk in occupied for pk, name in desks.items()}}
    if profile.role != 'admin':
        return result

    # Only expose an aggregate, including permitted remote shifts. Keep the
    # control operator separate even if their profile also has the team role.
    operator = _pump_operator_id(request)
    # Migration 0107 seeds a manual routing slot. It becomes a team member
    # only if the administrator configures the account.
    team = scoped_queryset(request, EmployeeProfile.objects.filter(
        role='call_center', is_active=True, user__is_active=True,
    ).exclude(user__username='flower-gandom', user__password='!'))
    if operator is not None:
        team = team.exclude(user_id=operator)
    result['team'] = team.aggregate(
        total=Count('pk'),
        present=Count('pk', filter=Q(user_id__in=active.order_by().values('user_id'))),
    )
    result['control'] = active.filter(user_id=operator).exists() if operator is not None else None
    return result
