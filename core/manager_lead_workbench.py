"""Read-only lead workbench for an opted-in internal manager.

Current business state, current contact-result field, and recorded outcome
history are separate. No phone activity is inferred from dates, assignment,
metadata edits, or a zero count of recorded events.
"""
from datetime import timedelta

from django.core.paginator import Paginator
from django.db.models import Count, Exists, F, OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone

from .all_leads_views import (
    HAS_BOOKING, OTHER_STATES, STATES, archive_queryset, comparison_flowers,
    date_boundary,
)
from .call_center_identity import call_center_display_name
from .call_plaque import OUTCOMES
from .jalali import format_jalali
from .lead_management_views import _management_flower_candidates
from .models import (
    Branch, CallCenterLeadGroup, EmployeeProfile, LeadCallProfile,
    LeadCallSession, LeadFollowUpLog, ReferralLead,
)

PAGE_SIZE = 40
CONTACT_LABELS = dict(ReferralLead.CONTACT_RESULT)
CALLBACK_FILTERS = (
    ('attention', 'نیازمند بررسی'),
    ('overdue', 'موعد گذشته'),
    ('today', 'موعد امروز'),
    ('future', 'موعد آینده'),
    ('unscheduled', 'موعد تعیین نشده'),
    ('unknown', 'بدون سابقه نتیجه'),
    ('blocked', 'عدم تماس'),
)


def manager_lead_workbench_enabled(request):
    profile = getattr(request.user, 'profile', None)
    return bool(
        request.user.is_authenticated and request.user.is_active
        and profile and profile.is_active and profile.role == 'internal_manager'
        and profile.preferred_theme == 'light'
    )


def _result_logs():
    # An empty result can stand for a metadata edit or an answered finalized
    # plaque, so do not count it as a new contact outcome.
    return LeadFollowUpLog.objects.filter(result__in=tuple(CONTACT_LABELS))


def _final_plaques():
    # Drafts/discards never evidence a result. Read only the outcome key for
    # the list, not the medical answers or notes in the snapshot.
    return LeadCallSession.objects.filter(state='final', data__outcome__in=tuple(OUTCOMES))


def _history_annotations():
    return {
        'logged_result_exists': Exists(_result_logs().filter(lead_id=OuterRef('pk'))),
        'final_result_exists': Exists(_final_plaques().filter(lead_id=OuterRef('pk'))),
        'blocked_contact': Exists(LeadCallProfile.objects.filter(lead_id=OuterRef('pk'), do_not_contact=True)),
    }


def _callback_queries(today):
    operable = (
        Q(status__in=('new', 'contacted', 'appointment'))
        & Q(archive_state__in=('new', 'contacted', 'follow_up', 'no_answer', 'appointment'))
        & Q(blocked_contact=False)
        & ~Q(contact_result__in=('won', 'sale_lost', 'not_interested', 'wrong_number'))
    )
    unscheduled = operable & Q(next_follow_up__isnull=True) & Q(archive_state__in=('new', 'follow_up', 'no_answer'))
    overdue = operable & Q(next_follow_up__lt=today)
    due_today = operable & Q(next_follow_up=today)
    future = operable & Q(next_follow_up__gt=today)
    return {
        'attention': overdue | due_today | unscheduled | (operable & Q(assigned_to__isnull=True)),
        'overdue': overdue,
        'today': due_today,
        'future': future,
        'unscheduled': unscheduled,
        'unknown': Q(logged_result_exists=False, final_result_exists=False),
        'blocked': Q(blocked_contact=True),
        '_operable': operable,
    }


def _params(request):
    keys = ('q', 'flower', 'state', 'callback', 'sort', 'from', 'to',
            'group', 'branch', 'scope', 'untouched', 'market')
    data = {key: request.GET.get(key, '').strip() for key in keys}
    data['sort'] = data['sort'] or 'newest'
    data['q'] = data['q'][:160]
    return data


def _apply_filters(queryset, params):
    # Existing archive links (comparison matrix/other dashboards) continue to
    # mean the same thing. No client-supplied filter can expand the scope.
    if params['scope'] == 'flowers':
        queryset = queryset.filter(assigned_to_id__in=comparison_flowers().values('pk'))
    elif params['scope']:
        raise ValueError('دامنه نامعتبر است.')
    for key, field in (('flower', 'assigned_to_id'), ('group', 'group_id'), ('branch', 'last_branch')):
        value = params[key]
        if value == 'none':
            queryset = queryset.filter(**{field + '__isnull': True})
        elif value:
            pk = int(value)
            if pk < 1:
                raise ValueError('فیلتر نامعتبر است.')
            queryset = queryset.filter(**{field: pk})
    if params['market'] in ('IR', 'TR'):
        queryset = queryset.filter(country__code=params['market'])
    elif params['market']:
        raise ValueError('کشور نامعتبر است.')
    state = params['state']
    if state == 'booked':
        queryset = queryset.filter(HAS_BOOKING)
    elif state == 'other':
        queryset = queryset.filter(archive_state__in=OTHER_STATES)
    elif state:
        if state not in STATES:
            raise ValueError('وضعیت نامعتبر است.')
        queryset = queryset.filter(archive_state=state)
    if params['untouched'] == '1':
        # This is the original archive filter; it means no current result
        # on a new lead, not proof of no telephone call.
        queryset = queryset.filter(status='new', contact_result='', archive_state='new')
    elif params['untouched']:
        raise ValueError('فیلتر نامعتبر است.')
    start = date_boundary(params['from']) if params['from'] else None
    end = date_boundary(params['to']) if params['to'] else None
    if start and end and start > end:
        raise ValueError('تاریخ شروع باید قبل از پایان باشد.')
    if start:
        queryset = queryset.filter(created_at__gte=start)
    if end:
        queryset = queryset.filter(created_at__lt=end + timedelta(days=1))
    if params['q']:
        query = params['q'].translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789'))
        queryset = queryset.filter(Q(full_name__icontains=query) | Q(phone__icontains=query) | Q(alternate_phone__icontains=query))
    return queryset


def _stamp(value):
    if not value:
        return ''
    local = timezone.localtime(value)
    return f'{format_jalali(local, persian_digits=False)} · {local:%H:%M}'


def _actor(event):
    return call_center_display_name(event.actor) if event.actor_id else 'ثبت‌کننده نامشخص'


def _event_data(event, *, plaque=False):
    if not event:
        return None
    label = OUTCOMES.get(event.outcome, '') if plaque else CONTACT_LABELS.get(event.result, '')
    return {
        'source': 'پلاک تماس' if plaque else 'پیگیری',
        'action': 'ثبت نهایی' if plaque else event.get_action_display(),
        'result': label,
        'actor': _actor(event),
        'at': _stamp(event.created_at),
        'time': event.created_at,
    }


def _history_for(leads):
    """Bounded, bulk queries; never attach full clinical snapshots to rows."""
    ids = [lead.pk for lead in leads]
    if not ids:
        return {}
    log_latest = _result_logs().filter(lead_id=OuterRef('pk')).order_by('-created_at', '-pk')
    plaque_latest = _final_plaques().filter(lead_id=OuterRef('pk')).order_by('-created_at', '-pk')
    latest_ids = ReferralLead.objects.filter(pk__in=ids).annotate(
        latest_log=Subquery(log_latest.values('pk')[:1]),
        latest_plaque=Subquery(plaque_latest.values('pk')[:1]),
    ).values('pk', 'latest_log', 'latest_plaque')
    latest_ids = list(latest_ids)
    logs = LeadFollowUpLog.objects.select_related('actor').only(
        'pk', 'actor', 'actor__first_name', 'actor__last_name', 'actor__username',
        'result', 'action', 'created_at',
    ).in_bulk(
        row['latest_log'] for row in latest_ids if row['latest_log']
    )
    plaques = LeadCallSession.objects.filter(pk__in=[
        row['latest_plaque'] for row in latest_ids if row['latest_plaque']
    ]).select_related('actor').annotate(outcome=F('data__outcome')).only(
        'pk', 'actor', 'actor__first_name', 'actor__last_name', 'actor__username',
        'created_at',
    ).in_bulk()
    log_counts = {
        row['lead_id']: row
        for row in LeadFollowUpLog.objects.filter(lead_id__in=ids).order_by().values('lead_id').annotate(
            attempts=Count('pk', filter=Q(action='attempt')),
            results=Count('pk', filter=Q(result__in=tuple(CONTACT_LABELS))),
        )
    }
    plaque_counts = {
        row['lead_id']: row['count']
        for row in _final_plaques().filter(lead_id__in=ids).order_by().values('lead_id').annotate(count=Count('pk'))
    }
    history = {}
    for item in latest_ids:
        candidates = [
            _event_data(logs.get(item['latest_log'])),
            _event_data(plaques.get(item['latest_plaque']), plaque=True),
        ]
        latest = max((event for event in candidates if event), key=lambda event: event['time'], default=None)
        counts = log_counts.get(item['pk'], {})
        history[item['pk']] = {
            'latest': latest,
            'attempts': counts.get('attempts', 0),
            'result_logs': counts.get('results', 0),
            'plaques': plaque_counts.get(item['pk'], 0),
        }
    return history


def _row(lead, history, today):
    row = {
        'id': lead.pk,
        'name': lead.full_name,
        'assigned': call_center_display_name(lead.assigned_to) if lead.assigned_to_id else 'بدون مسئول',
        'state': lead.archive_state,
        'state_label': STATES[lead.archive_state],
        'result': CONTACT_LABELS.get(lead.contact_result, ''),
        'created': _stamp(lead.created_at),
        'history': history,
        'due_date': '',
        'due_time': '',
    }
    if lead.blocked_contact:
        row.update(due_label='عدم تماس', due_tone='blocked')
    elif (
        lead.status not in ('new', 'contacted', 'appointment')
        or lead.archive_state not in ('new', 'contacted', 'follow_up', 'no_answer', 'appointment')
        or lead.contact_result in ('won', 'sale_lost', 'not_interested', 'wrong_number')
    ):
        row.update(due_label='بدون پیگیری باز در این وضعیت', due_tone='neutral')
    elif lead.next_follow_up:
        row['due_date'] = format_jalali(lead.next_follow_up, persian_digits=False)
        row['due_time'] = lead.next_follow_up_time.strftime('%H:%M') if lead.next_follow_up_time else 'ساعت ثبت نشده'
        if lead.next_follow_up < today:
            row.update(due_label='موعد گذشته', due_tone='danger')
        elif lead.next_follow_up == today:
            row.update(due_label='موعد امروز', due_tone='warning')
        else:
            row.update(due_label='موعد آینده', due_tone='ok')
    elif lead.archive_state in ('new', 'follow_up', 'no_answer'):
        row.update(due_label='موعد تعیین نشده', due_tone='warning')
    else:
        row.update(due_label='موعدی ثبت نشده', due_tone='neutral')
    return row


def manager_lead_workbench(request):
    """Called only after the existing management_required guard."""
    params = _params(request)
    today = timezone.localdate()
    base = archive_queryset(request).annotate(**_history_annotations())
    conditions = _callback_queries(today)
    error = ''
    try:
        if params['callback'] and params['callback'] not in dict(CALLBACK_FILTERS):
            raise ValueError('فیلتر پیگیری نامعتبر است.')
        if params['sort'] not in ('newest', 'oldest', 'due'):
            raise ValueError('مرتب‌سازی نامعتبر است.')
        filtered = _apply_filters(base, params)
    except (ValueError, TypeError, OverflowError):
        # Never silently display the full archive on an invalid filter.
        error = 'فیلتر یا تاریخ نامعتبر است؛ تاریخ را مثل 1405/08/19 وارد کنید.'
        filtered = base.none()
    counts = filtered.order_by().aggregate(
        total=Count('pk'),
        **{key: Count('pk', filter=conditions[key]) for key, _ in CALLBACK_FILTERS},
    )
    if params['callback'] in dict(CALLBACK_FILTERS) and not error:
        filtered = filtered.filter(conditions[params['callback']])
    if params['sort'] == 'oldest':
        order = ('created_at', 'pk')
    elif params['sort'] == 'due':
        order = (F('next_follow_up').asc(nulls_last=True), F('next_follow_up_time').asc(nulls_last=True), 'pk')
    else:
        order = ('-created_at', '-pk')
    fields = ('pk', 'full_name', 'assigned_to', 'assigned_to__user__first_name',
              'assigned_to__user__last_name', 'assigned_to__user__username',
              'status', 'contact_result', 'created_at', 'next_follow_up', 'next_follow_up_time')
    page = Paginator(filtered.select_related('assigned_to__user').only(*fields).order_by(*order), PAGE_SIZE).get_page(request.GET.get('page'))
    page.object_list = list(page.object_list)
    history = _history_for(page.object_list)
    rows = [_row(lead, history[lead.pk], today) for lead in page.object_list]
    root = reverse('management_all_leads')
    query = request.GET.copy()
    for key in ('page', 'detail', 'view'):
        query.pop(key, None)
    tabs = []
    for key, label in (('', 'همه'),) + CALLBACK_FILTERS:
        tab_query = query.copy()
        tab_query.pop('callback', None)
        if key:
            tab_query['callback'] = key
        tab_url = root + ('?' + tab_query.urlencode() if tab_query else '')
        tabs.append({'key': key, 'label': label, 'url': tab_url,
                     'count': counts[key or 'total'] or 0, 'active': params['callback'] == key})
    page_query = query.urlencode()
    detail_url = root + '?' + (page_query + '&' if page_query else '') + 'page=' + str(page.number)
    archive_query = query.copy()
    archive_query.pop('callback', None)
    archive_query.pop('market', None)
    archive_query['view'] = 'archive'
    if archive_query.get('sort') == 'due':
        archive_query.pop('sort', None)
    detail = None
    if request.GET.get('detail') and not error:
        try:
            lead_id = int(request.GET['detail'])
        except (ValueError, OverflowError, TypeError):
            lead_id = 0
        if not (1 <= lead_id <= 9223372036854775807):
            lead_id = 0
        lead = get_object_or_404(base.select_related('assigned_to__user').only(*fields), pk=lead_id)
        detail = _row(lead, _history_for([lead])[lead.pk], today)
        # Keep the two histories separate. A finalized plaque may also write
        # a callback log, so they cannot be summed as unique phone calls.
        detail['logs'] = [
            _event_data(event) for event in LeadFollowUpLog.objects.filter(lead=lead)
            .select_related('actor').only('pk', 'actor', 'actor__first_name', 'actor__last_name',
                                          'actor__username', 'result', 'action', 'created_at').order_by('-created_at', '-pk')[:30]
        ]
        events = _final_plaques().filter(lead=lead).select_related('actor').annotate(
            outcome=F('data__outcome')
        ).only('pk', 'actor', 'actor__first_name', 'actor__last_name', 'actor__username', 'created_at').order_by('-created_at', '-pk')[:30]
        detail['plaque_events'] = [_event_data(event, plaque=True) for event in events]
    return render(request, 'core/manager_lead_workbench.html', {
        'root_url': root,
        'archive_url': root + '?' + archive_query.urlencode(),
        'params': params, 'error': error, 'tabs': tabs, 'rows': rows,
        'page': page, 'page_query': page_query, 'detail_url': detail_url,
        'detail': detail, 'checked_at': _stamp(timezone.now()), 'states': STATES.items(),
        'flowers': [(p.pk, call_center_display_name(p)) for p in EmployeeProfile.objects.filter(
            Q(role='call_center') | Q(assigned_referral_leads__isnull=False)
            | Q(pk__in=_management_flower_candidates().values('pk'))
        ).select_related('user').only('pk', 'user', 'user__first_name', 'user__last_name', 'user__username').distinct()],
        'branches': Branch.objects.all().order_by('name'),
        'groups': CallCenterLeadGroup.objects.all().order_by('name'),
    }, status=400 if error else 200)
