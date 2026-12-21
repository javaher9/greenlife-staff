"""Read-only, permission-scoped lead priorities for management and call-center staff.

The caller supplies the authorized queryset (including owner for an operator).
Only suggest records. Never schedule a call, change ownership, or send an alert.
"""
import re
from datetime import datetime, timedelta
from functools import reduce
from operator import or_
from zoneinfo import ZoneInfo

from django.db.models import Case, CharField, Count, Exists, F, OuterRef, Q, Subquery, Value, When, Window
from django.db.models.functions import Cast, Coalesce, RowNumber
from django.urls import reverse

from .all_leads_views import HAS_BOOKING
from .animated_lead_journey import receipt_leads, recorded_contact
from .assistant_queue_models import OPEN_ASSISTANT_JOB_STATES
from .call_center_identity import call_center_display_name
from .call_plaque_models import LeadCallProfile
from .jalali import format_jalali
from .lead_routing import _live_assignment_allowed
from .models import LeadContactPhone, LeadFollowUpLog

TEHRAN = ZoneInfo('Asia/Tehran')
PAGE_SIZE = 6
WINDOW_DAYS = 7
RETRY_HOURS = 24
PRIORITY = ('first', 'due', 'unassigned', 'retry')


def _eligible(leads):
    # Missing JSON keys are not a refusal. Test for a positive match in EXISTS
    # instead of negating a JSON field comparison that can evaluate to SQL NULL.
    blocked = LeadCallProfile.objects.filter(lead_id=OuterRef('pk')).filter(
        Q(do_not_contact=True) | Q(data__followup_consent='no') | Q(draft__isnull=False))
    extra = LeadContactPhone.objects.filter(lead_id=OuterRef('pk')).exclude(phone='')
    return (leads.order_by().filter(
        status__in=('new', 'contacted'), contact_result__in=('', 'follow_up', 'no_answer'),
        school_enrollment__isnull=True,
    ).filter(
        Q(assigned_to__isnull=True) |
        Q(assigned_to__is_active=True, assigned_to__user__is_active=True, assigned_to__role='call_center')
    ).exclude(assistant_call_jobs__status__in=OPEN_ASSISTANT_JOB_STATES)
        .filter(~Q(phone='') | ~Q(alternate_phone='') | Exists(extra))
        .exclude(Exists(blocked)).exclude(HAS_BOOKING).exclude(sale__status__in=('approved', 'paid'))
        .alias(work_key=Cast('pk', CharField()))
        .exclude(work_key__in=receipt_leads('approved'))
        .exclude(work_key__in=receipt_leads('pending')))


def first_call_recovery(leads, now, flower_id, page, *, operator=False):
    """All ages, restricted to one active owner within the caller's visible leads."""
    waiting = _eligible(leads.filter(
        assigned_to_id=flower_id, status='new', contact_result='', next_follow_up__isnull=True,
    )).exclude(recorded_contact()).alias(
        waiting_since=Coalesce('assigned_at', 'created_at')
    ).filter(waiting_since__lte=now)
    if operator:
        waiting = waiting.filter(waiting_since__lt=now - timedelta(days=WINDOW_DAYS))
    total = waiting.count()
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    offset = (page - 1) * PAGE_SIZE
    batch = waiting.select_related('assigned_to__user').order_by(
        'waiting_since', 'pk')[offset:offset + PAGE_SIZE]
    return dict(selected='first', counts={'first': total}, page=page, pages=pages,
                rows=[_row(lead, 'first', now, operator) for lead in batch])


def _queues(now, include_unassigned):
    start = now - timedelta(days=WINDOW_DAYS)
    fresh = Q(status='new', contact_result='', next_follow_up__isnull=True) & ~recorded_contact()
    assigned = Q(assigned_to__isnull=False)

    # A quick "no answer" can leave today's promised date in place. Do not
    # immediately propose the same callback again after its recorded attempt.
    handled = LeadFollowUpLog.objects.filter(
        lead_id=OuterRef('pk'), previous_date=OuterRef('next_follow_up'), action__in=('attempt', 'closed'),
    ).filter(Q(previous_time=OuterRef('next_follow_up_time')) |
             Q(previous_time__isnull=True, lead__next_follow_up_time__isnull=True))
    # A finalized answered plaque may also retain today's promise, and its
    # history entry can be an ordinary edit. Only suppress on actual evidence.
    answered = LeadCallProfile.objects.filter(
        lead_id=OuterRef('pk'), latest_session__state='final',
        latest_session__data__outcome='answered',
        latest_session__created_at__date=OuterRef('next_follow_up'),
    ).filter(Q(lead__next_follow_up_time__isnull=True) |
             Q(latest_session__created_at__time__gte=OuterRef('next_follow_up_time')))
    reached = (Q(next_follow_up__lt=now.date()) |
               (Q(next_follow_up=now.date()) &
                (Q(next_follow_up_time__isnull=True) | Q(next_follow_up_time__lte=now.time()))))

    return {
        'unassigned': (fresh & ~assigned & Q(created_at__range=(start, now))
                       if include_unassigned else Q(pk__in=[])),
        'first': fresh & assigned & Q(work_start__range=(start, now)),
        'due': assigned & reached & ~Q(Exists(handled)) & ~Q(Exists(answered)),
        # Require a real attempt. A metadata edit or an imported status alone
        # does not prove either an attempt or the length of the cooldown.
        'retry': assigned & Q(contact_result='no_answer', next_follow_up__isnull=True,
                              work_attempt__range=(start, now - timedelta(hours=RETRY_HOURS))),
    }


def _row(lead, selected, now, operator):
    if selected == 'due':
        day, clock = lead.next_follow_up, lead.next_follow_up_time
        since = datetime.combine(day, clock, tzinfo=TEHRAN) if clock else None
        reason = 'موعد ' + format_jalali(day, persian_digits=False)
        reason += clock.strftime(' · %H:%M') if clock else ' · بدون ساعت'
    elif selected == 'retry':
        since, reason = lead.last_attempt, 'تلاش بی‌پاسخ · بدون موعد بعدی'
    elif selected == 'unassigned':
        since, reason = lead.created_at, 'در انتظار تعیین مسئول'
    else:
        since = lead.assigned_at or lead.created_at
        reason = 'در انتظار تماس اول'
    # Some imports store a phone number as the display name.
    name = re.sub(r'\+?\d[\d\s().-]{5,}\d', '', lead.full_name).strip()
    return {
        'id': lead.pk, 'desk': selected, 'name': name or 'بدون نام',
        'flower': call_center_display_name(lead.assigned_to) or 'بدون مسئول',
        'url': reverse('call_center_lead' if operator else 'management_lead_follow_up', args=[lead.pk]),
        'reason': reason, 'ageMinutes': int((now - since).total_seconds() // 60) if since else None,
    }


def _candidate_scope(leads, now):
    attempts = LeadFollowUpLog.objects.filter(
        lead_id=OuterRef('pk'), action='attempt', result='no_answer',
    ).order_by('-created_at', '-pk')
    # Narrow to potential work before checking booking, call and deposit history.
    recent = now - timedelta(days=WINDOW_DAYS)
    candidates = leads.filter(
        Q(next_follow_up__lte=now.date()) | Q(created_at__gte=recent) |
        Q(assigned_at__gte=recent) | Q(contact_result='no_answer', updated_at__gte=recent)
    )
    return _eligible(candidates).alias(
        work_start=Coalesce('assigned_at', 'created_at'),
        work_attempt=Subquery(attempts.values('created_at')[:1]),
    )


def _classify(scope, filters):
    return scope.annotate(desk=Case(
        *(When(predicate, then=Value(key)) for key, predicate in filters.items()),
        output_field=CharField(),
    ))


def classified_leads(leads, now):
    """Apply the same policy to a caller-scoped queryset for scheduled scans."""
    now = now.astimezone(TEHRAN)
    filters = _queues(now, _live_assignment_allowed(now))
    return _classify(_candidate_scope(leads, now), filters).filter(desk__isnull=False)


def _blended(scope, filters, now):
    """One row from each non-empty desk per round, before applying pagination."""
    # Apply the full eligibility predicates once. On this disjoint subset we
    # can partition by inexpensive fields without repeating history subqueries.
    queue = scope.filter(reduce(or_, filters.values())).annotate(
        lane=Case(
            When(assigned_to__isnull=True, then=Value(PRIORITY.index('unassigned'))),
            When(next_follow_up__isnull=False, then=Value(PRIORITY.index('due'))),
            When(contact_result='no_answer', then=Value(PRIORITY.index('retry'))),
            default=Value(PRIORITY.index('first')),
        ),
        last_attempt=Case(When(contact_result='no_answer', next_follow_up__isnull=True,
                               then=F('work_attempt'))),
    )
    # Give fresh assignments and reached, timed promises today exposure even
    # when old backlogs are large. The individual desks remain oldest first.
    urgent = Case(
        When(next_follow_up=now.date(), next_follow_up_time__isnull=False, then=Value(0)),
        When(lane=PRIORITY.index('first'), work_start__gte=now - timedelta(hours=2), then=Value(0)),
        default=Value(1),
    )
    within_desk = [
        urgent, F('next_follow_up').asc(), F('next_follow_up_time').asc(nulls_last=True),
        F('last_attempt').asc(), Case(
            When(lane=PRIORITY.index('first'), then=F('work_start')),
            When(lane=PRIORITY.index('unassigned'), then=F('created_at')),
        ), F('pk').asc(),
    ]
    return queue.alias(position=Window(
        expression=RowNumber(), partition_by=F('lane'), order_by=within_desk,
    )).order_by('position', 'lane')


def worklists(leads, now, *, selected='first', page=1, operator=False):
    """Calculate disjoint counts and one bounded page with two SQL statements."""
    now = now.astimezone(TEHRAN)
    routing_open = _live_assignment_allowed(now)
    filters = _queues(now, routing_open and not operator)
    scope = _candidate_scope(leads, now)
    grouped = _classify(scope, filters).values('desk').annotate(total=Count('pk'))
    counts = dict.fromkeys(filters, 0)
    for group in grouped:
        if group['desk']:
            counts[group['desk']] = group['total']
    if selected not in filters or (operator and selected == 'unassigned'):
        selected = 'auto'
    total = sum(counts.values()) if selected == 'auto' else counts[selected]
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    try:
        page = max(1, min(int(page), pages))
    except (TypeError, ValueError):
        page = 1
    offset = (page - 1) * PAGE_SIZE
    rows = []
    if total:
        if selected == 'auto':
            queue = _blended(scope, filters, now)
        else:
            queue = scope.filter(filters[selected])
            if selected == 'retry':
                queue = queue.annotate(last_attempt=F('work_attempt'))
            ordering = {
                'unassigned': ('created_at',), 'first': ('work_start',),
                'due': ('next_follow_up', F('next_follow_up_time').asc(nulls_last=True)),
                'retry': ('last_attempt',),
            }
            queue = queue.order_by(*ordering[selected], 'pk')
        batch = queue.select_related('assigned_to__user').only(
            'full_name', 'created_at', 'assigned_at', 'next_follow_up', 'next_follow_up_time',
            'assigned_to__user__first_name', 'assigned_to__user__last_name', 'assigned_to__user__username',
        )[offset:offset + PAGE_SIZE]
        for lead in batch:
            desk = PRIORITY[lead.lane] if selected == 'auto' else selected
            rows.append(_row(lead, desk, now, operator))
    return dict(counts=counts, selected=selected, rows=rows, page=page, pages=pages,
                routingOpen=routing_open, pageSize=PAGE_SIZE, retryHours=RETRY_HOURS,
                windowDays=WINDOW_DAYS)
