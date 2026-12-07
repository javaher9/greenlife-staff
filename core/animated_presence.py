"""Attendance indicators for the read-only management room."""
from collections import defaultdict

from django.conf import settings
from django.db.models import Count, Q, Value
from django.db.models.functions import Coalesce, Lower, Replace, Trim
from django.utils import timezone

from .country_workspace import scoped_queryset
from .models import Attendance, EmployeeProfile


def open_attendance(now):
    return Attendance.objects.filter(
        date=timezone.localdate(now), status__in=('present', 'late'),
        check_in__lte=now, check_out__isnull=True,
        user__is_active=True, user__profile__is_active=True,
    )


def pump_presence(request, now):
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
    if not visible.exists():
        return None
    return open_attendance(now).filter(user_id=users[0]).exists()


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
