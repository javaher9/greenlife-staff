"""Read-only, cursor-paginated management archive; no synthetic lead data."""
from datetime import date, datetime, time, timedelta
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db.models import Case, CharField, Count, Exists, OuterRef, Q, Subquery, Value, When
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_GET
from django.views.decorators.cache import never_cache

from .call_center_identity import call_center_display_name
from .call_plaque import call_plaque_summaries
from .jalali import format_jalali, gregorian_to_jalali, jalali_to_gregorian
from .lead_management_views import ALLOWED_ROLES, _lead_hub_queryset, _management_flower_candidates
from .models import Branch, CallCenterLeadGroup, EmployeeProfile, ReferralLead, VisitAppointment

PAGE_SIZE = 120
CURSOR_SALT = 'management-all-leads-v1'
STATES = {
    'new': 'جدید', 'contacted': 'تماس گرفته شد', 'follow_up': 'نیاز به پیگیری',
    'no_answer': 'پاسخ نداد', 'appointment': 'نوبت داده شد', 'visited': 'مراجعه کرد',
    'no_show': 'مراجعه نکرد', 'won': 'پکیج موفق', 'sale_lost': 'پکیج ناموفق',
    'not_interested': 'تمایل ندارد', 'wrong_number': 'شماره اشتباه', 'cancelled': 'نوبت لغو شد',
}
COMPARISON_PERIODS = {
    'day': 'امروز', 'week': 'این هفته', 'month': 'این ماه', 'year': 'امسال', 'all': 'کل',
}
COMPARISON_STATES = ('new', 'appointment', 'no_answer', 'follow_up', 'contacted', 'visited')
OTHER_STATES = tuple(state for state in STATES if state not in COMPARISON_STATES)
# Keep the first booking in the numerator even after a visit or cancellation.
# Older lead records may have a recorded booking without a visit row.
HAS_BOOKING = (
    Q(first_appointment_by__isnull=False)
    | Q(status='appointment')
    | Q(contact_result='appointment')
    | Q(Exists(VisitAppointment.objects.filter(lead_id=OuterRef('pk'))))
)


def management_required(view):
    @wraps(view)
    @login_required
    def wrapped(request, *args, **kwargs):
        profile = getattr(request.user, 'profile', None)
        if not (request.user.is_active and profile and profile.is_active and profile.role in ALLOWED_ROLES):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped


def archive_queryset(request):
    latest = VisitAppointment.objects.filter(lead_id=OuterRef('pk')).order_by('-created_at', '-pk')
    qs = _lead_hub_queryset(request, ReferralLead.objects.all()).annotate(
        last_visit_status=Subquery(latest.values('status')[:1]),
        last_branch=Subquery(latest.values('branch_id')[:1]),
        last_plan_status=Subquery(latest.values('consultation_plan__status')[:1]),
    )
    # A missing payment, expired appointment or draft plan is not a failed sale/no-show.
    return qs.annotate(archive_state=Case(
        When(Q(last_plan_status__in=('paid', 'partial_paid')) | Q(sale__status__in=('approved', 'paid')) | Q(status='won'), then=Value('won')),
        When(last_plan_status='no_sale', then=Value('sale_lost')),
        When(contact_result='won', then=Value('won')),
        When(contact_result='sale_lost', then=Value('sale_lost')),
        When(last_visit_status='no_show', then=Value('no_show')),
        When(Q(last_visit_status__in=('arrived', 'completed')) | Q(status='visited'), then=Value('visited')),
        When(last_visit_status='booked', then=Value('appointment')),
        When(last_visit_status='cancelled', then=Value('cancelled')),
        # A newer appointment/closure or scheduled follow-up is the current
        # business state. Do not let an older "no answer" mask those facts.
        # Unchanged/no-new-attempt leads still display their last real result.
        When(status='appointment', then=Value('appointment')),
        When(contact_result='wrong_number', then=Value('wrong_number')),
        When(status='lost', then=Value('not_interested')),
        When(status='contacted', next_follow_up__isnull=False, then=Value('follow_up')),
        *[When(contact_result=key, then=Value(key)) for key in ('follow_up', 'no_answer', 'appointment', 'not_interested')],
        When(status='contacted', then=Value('contacted')),
        default=Value('new'), output_field=CharField(),
    ))


@never_cache
@require_GET
@management_required
def all_leads(request):
    from .manager_lead_workbench import manager_lead_workbench, manager_lead_workbench_enabled
    if manager_lead_workbench_enabled(request) and request.GET.get('view') != 'archive':
        return manager_lead_workbench(request)
    return render(request, 'core/all_leads.html', {
        'flowers': [(p.pk, call_center_display_name(p)) for p in EmployeeProfile.objects.filter(
            Q(role='call_center') | Q(assigned_referral_leads__isnull=False)
            | Q(pk__in=_management_flower_candidates().values('pk'))
        ).select_related('user').distinct()],
        'branches': Branch.objects.all().order_by('name'),
        'groups': CallCenterLeadGroup.objects.all().order_by('name'),
        'states': STATES.items(),
        'comparison_periods': COMPARISON_PERIODS.items(),
    })


def date_boundary(value):
    digits = value.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789'))
    year, month, day = map(int, digits.replace('-', '/').split('/'))
    if not (1300 <= year <= 1500 and 1 <= month <= 12 and 1 <= day <= (31 if month <= 6 else 30)):
        raise ValueError('تاریخ نامعتبر است.')
    converted = date(*jalali_to_gregorian(year, month, day))
    if gregorian_to_jalali(converted.year, converted.month, converted.day) != (year, month, day):
        raise ValueError('تاریخ نامعتبر است.')
    return timezone.make_aware(datetime.combine(converted, time.min))


def comparison_flowers():
    return EmployeeProfile.objects.filter(
        Q(role='call_center') | Q(pk__in=_management_flower_candidates().values('pk'))
    )


def comparison_dates(period, today):
    if period == 'all':
        return '', ''
    start = today
    if period == 'week':
        start -= timedelta(days=(today.weekday() + 2) % 7)
    if period in ('month', 'year'):
        year, month, _ = gregorian_to_jalali(today.year, today.month, today.day)
        start = date(*jalali_to_gregorian(year, month if period == 'month' else 1, 1))
    return tuple(format_jalali(day, persian_digits=False) for day in (start, today))


@require_GET
@management_required
def all_leads_comparison(request):
    period = request.GET.get('period', 'week')
    if period not in COMPARISON_PERIODS:
        return JsonResponse({'error': 'بازهٔ گزارش نامعتبر است.'}, status=400)
    date_from, date_to = comparison_dates(period, timezone.localdate())
    flowers = comparison_flowers()
    qs = archive_queryset(request).filter(assigned_to_id__in=flowers.values('pk'))
    if date_from:
        qs = qs.filter(
            created_at__gte=date_boundary(date_from),
            created_at__lt=date_boundary(date_to) + timedelta(days=1),
        )
    grouped = qs.order_by().values('assigned_to_id', 'archive_state').annotate(
        total=Count('pk'), booked=Count('pk', filter=HAS_BOOKING),
    )
    counts = {}
    for group in grouped:
        row = counts.setdefault(group['assigned_to_id'], {'total': 0, 'booked': 0, 'states': {}})
        state = group['archive_state']
        state = state if state in COMPARISON_STATES else 'other'
        row['states'][state] = row['states'].get(state, 0) + group['total']
        row['total'] += group['total']
        row['booked'] += group['booked']
    roster = flowers.filter(
        Q(is_active=True, user__is_active=True) | Q(pk__in=counts),
    ).select_related('user').order_by('pk')
    response = JsonResponse({
        'from': date_from, 'to': date_to,
        'statuses': [{'id': state, 'label': STATES[state]} for state in COMPARISON_STATES]
        + [{'id': 'other', 'label': 'سایر وضعیت‌ها'}],
        'flowers': [{
            'id': flower.pk, 'name': call_center_display_name(flower),
            **counts.get(flower.pk, {'total': 0, 'booked': 0, 'states': {}}),
        } for flower in roster],
    }, json_dumps_params={'ensure_ascii': False})
    response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
@management_required
def all_leads_data(request):
    params = {key: request.GET.get(key, '').strip() for key in ('q', 'flower', 'branch', 'group', 'state', 'from', 'to', 'untouched', 'sort')}
    # Omit an empty scope to keep previously issued archive cursors valid.
    if request.GET.get('scope'):
        params['scope'] = request.GET['scope']
    qs = archive_queryset(request)
    try:
        if params.get('scope') == 'flowers':
            qs = qs.filter(assigned_to_id__in=comparison_flowers().values('pk'))
        elif 'scope' in params:
            raise ValueError('دامنهٔ گزارش نامعتبر است.')
        for key, field in (('flower', 'assigned_to_id'), ('branch', 'last_branch'), ('group', 'group_id')):
            if params[key]:
                if params[key] == 'none':
                    qs = qs.filter(**{field + '__isnull': True})
                else:
                    qs = qs.filter(**{field: int(params[key])})
        if params['state'] == 'booked':
            qs = qs.filter(HAS_BOOKING)
        elif params['state'] == 'other':
            qs = qs.filter(archive_state__in=OTHER_STATES)
        elif params['state']:
            if params['state'] not in STATES:
                raise ValueError('وضعیت نامعتبر است.')
            qs = qs.filter(archive_state=params['state'])
        if params['untouched'] == '1':
            qs = qs.filter(status='new', contact_result='', archive_state='new')
        if params['from']:
            qs = qs.filter(created_at__gte=date_boundary(params['from']))
        if params['to']:
            qs = qs.filter(created_at__lt=date_boundary(params['to']) + timedelta(days=1))
        if params['from'] and params['to'] and date_boundary(params['from']) > date_boundary(params['to']):
            raise ValueError('تاریخ شروع باید قبل از پایان باشد.')
        if params['q']:
            query = params['q'][:160].translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789'))
            qs = qs.filter(Q(full_name__icontains=query) | Q(phone__icontains=query) | Q(alternate_phone__icontains=query))
        total = None if request.GET.get('cursor') else qs.count()
        ascending = params['sort'] == 'oldest'
        if request.GET.get('cursor'):
            cursor = signing.loads(request.GET['cursor'], salt=CURSOR_SALT, max_age=86400)
            if cursor['filters'] != params:
                raise ValueError('فیلترها تغییر کرده‌اند؛ فهرست را تازه کنید.')
            point = parse_datetime(cursor['date'])
            if point is None:
                raise ValueError('نشانگر نامعتبر است.')
            op = 'gt' if ascending else 'lt'
            qs = qs.filter(Q(**{'created_at__' + op: point}) | Q(created_at=point, **{'pk__' + op: cursor['id']}))
        order = ('created_at', 'pk') if ascending else ('-created_at', '-pk')
        rows = list(qs.select_related('assigned_to__user').order_by(*order)[:PAGE_SIZE + 1])
    except (ValueError, TypeError, KeyError, signing.BadSignature):
        return JsonResponse({'error': 'فیلتر یا تاریخ نامعتبر است؛ تاریخ را به شکل 1405/08/19 وارد کنید.'}, status=400)
    more = len(rows) > PAGE_SIZE
    rows = rows[:PAGE_SIZE]
    summaries = call_plaque_summaries([lead.pk for lead in rows])
    next_cursor = signing.dumps({'date': rows[-1].created_at.isoformat(), 'id': rows[-1].pk, 'filters': params}, salt=CURSOR_SALT) if more else None
    response = JsonResponse({'total': total, 'next': next_cursor, 'items': [{
        'id': lead.pk, 'name': lead.full_name,
        'flower': call_center_display_name(lead.assigned_to) if lead.assigned_to_id else 'بدون مسئول',
        'date': format_jalali(timezone.localtime(lead.created_at), persian_digits=False),
        'state': lead.archive_state, 'label': STATES[lead.archive_state],
        'url': reverse('referral_lead_manage', args=[lead.pk]),
        'plaque_url': reverse('call_center_call_plaque', args=[lead.pk]),
        'readiness': summaries.get(lead.pk),
    } for lead in rows]}, json_dumps_params={'ensure_ascii': False})
    response['Cache-Control'] = 'private, no-store'
    return response
