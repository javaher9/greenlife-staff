"""Appointment registration cohorts and configured equipment for the management room."""
from collections import Counter, defaultdict
from datetime import datetime, time
from zoneinfo import ZoneInfo

from django.db.models import Count, Exists, Max, OuterRef, Q, Sum
from django.urls import reverse

from .animated_presence import reception_presence
from .animated_agent_operations import visible_branches
from .device_booking_models import BranchDeviceTypeStatus, PhysicalDevice
from .finance_reporting import month_edges
from .me_members_views import may_manage
from .models import FinancialTransaction, VisitAppointment
from .sales_target_views import _millions


CENTRES = {
    'نیاوران': ('نیاوران', 'niavaran'),
    'پونک': ('پونک', 'ponak', 'pounak', 'poonak'),
    'اصفهان': ('اصفهان', 'isfahan', 'esfahan'),
}
TEHRAN = ZoneInfo('Asia/Tehran')


def centre_snapshot(request, now):
    """All totals include cancellations. Completion is the current status of that cohort."""
    branches = visible_branches(request)
    profile = request.user.profile
    limited = not (request.user.is_superuser or profile.role == 'admin')
    ids_by_centre = defaultdict(list)
    active_by_centre = defaultdict(list)
    for branch_id, label, active in branches.order_by('pk').values_list('pk', 'name', 'is_active'):
        normalized = label.casefold().translate(str.maketrans('يك', 'یک')).replace('\u200c', '')
        for name, aliases in CENTRES.items():
            if any(alias in normalized for alias in aliases):
                ids_by_centre[name].append(branch_id)
                if active:
                    active_by_centre[name].append((branch_id, label))
                break

    ids = [pk for group in ids_by_centre.values() for pk in group]
    local_day = now.astimezone(TEHRAN).date()
    active_ids = [pk for group in active_by_centre.values() for pk, _ in group]
    reception = reception_presence(active_ids, now)
    can_read_sales = (getattr(request.user, 'is_authenticated', False) and may_manage(request.user)
                      and getattr(request, 'country_scope_code', '') in ('', 'IR', 'ALL'))
    sales = {}
    if can_read_sales:
        sales = dict(FinancialTransaction.objects.filter(
            source='manual', entry_type='inc', review_status='approved', branch_id__in=ids,
            occurred_at__gte=datetime.combine(local_day, time.min, tzinfo=TEHRAN), occurred_at__lte=now,
        ).order_by().values('branch_id').annotate(total=Sum('amount')).values_list('branch_id', 'total'))
    start_day, _ = month_edges(local_day)
    start = datetime.combine(start_day, time.min, tzinfo=TEHRAN)
    rows = VisitAppointment.objects.filter(branch_id__in=ids, created_at__lte=now).order_by().values(
        'branch_id', 'status',
    ).annotate(all=Count('pk'), month=Count('pk', filter=Q(created_at__gte=start)))
    transfers = dict(VisitAppointment.objects.filter(
        branch_id__in=active_ids, source='call_center', created_at__gte=datetime.combine(local_day, time.min, tzinfo=TEHRAN),
        created_at__lte=now,
    ).order_by().values('branch_id').annotate(last=Max('created_at')).values_list('branch_id', 'last'))
    by_branch = defaultdict(lambda: {'month': Counter(), 'all': Counter()})
    for row in rows:
        for period in ('month', 'all'):
            by_branch[row['branch_id']][period][row['status']] = row[period]

    disabled = BranchDeviceTypeStatus.objects.filter(
        branch_id=OuterRef('branch_id'), device_type_id=OuterRef('device_type_id'), is_active=False,
    )
    devices = dict(PhysicalDevice.objects.filter(branch_id__in=ids).order_by().values('branch_id').annotate(
        active=Count('pk', filter=Q(is_active=True, device_type__is_active=True) & ~Exists(disabled)),
    ).values_list('branch_id', 'active'))
    cards = []
    for name in CENTRES:
        branch_ids = ids_by_centre[name]
        if not branch_ids and (limited or getattr(request, 'country_scope_code', '') not in ('', 'IR', 'ALL')):
            continue
        active = active_by_centre[name]
        equipment = None
        if active and all(pk in devices for pk, _ in active):
            equipment = sum(devices[pk] for pk, _ in active)
        desks = [reception[pk] for pk, _ in active if pk in reception]
        card = {
            'branchIds': [pk for pk, _ in active],
            'lastReferral': max((transfers[pk].isoformat() for pk, _ in active if pk in transfers), default=None),
            'receptionPresent': sum(desks) if desks else None,
            'salesToday': round(float(_millions(sum(sales.get(pk, 0) for pk in branch_ids))), 2)
                          if can_read_sales and branch_ids else None,
            'name': name, 'available': bool(branch_ids), 'devices': equipment,
            'schedules': [{'label': label, 'url': f"{reverse('appointment_schedule')}?branch={pk}&appearance=dark"}
                          for pk, label in active],
        }
        for period in ('month', 'all'):
            statuses = Counter()
            for pk in branch_ids:
                statuses.update(by_branch[pk][period])
            card[period] = {
                'total': sum(statuses.values()), **{key: statuses[key] for key, _ in VisitAppointment.STATUS},
            }
        cards.append(card)
    return cards
