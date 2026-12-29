import hashlib
import json
from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django import template
from django.conf import settings
from core.verified_flower_sales import effective_owner_expression
from core.call_center_identity import finance_arghavan_id
from django.core.paginator import Paginator
from django.db.models import Count, Sum, Max, Q, Case, When, Value, CharField, IntegerField
from django.db.models.functions import Coalesce, Cast, TruncDate
from django.http import QueryDict
from django.utils import timezone

from core.animated_presence import finance_presence
from core.jalali import LATIN_DIGITS
from core.finance_payment_methods import (
    PAYMENT_LABELS,
    canonical_payment_method as _canonical_payment,
    payment_channel_expression as _payment_channel,
    payment_method_q as _payment_q,
)
from core.crm_income_archive import archived_income_q, archived_income_rows, reportable_income_rows
from core.finance_reporting import jalali_label, period_days, period_navigation, resolve_reporting_scope
from core.models import Branch, EmployeeProfile, FinancialTransaction, ReferralLead, VisitAppointment

register = template.Library()


@register.simple_tag
def finance_period_navigation(date_value, period):
    return period_navigation(date_value, period)

ZERO = Decimal('0')

BRANCH_PALETTE = {
    'نیاوران': '#8b5cf6',
    'پونک': '#3b82f6',
    'اصفهان': '#16d888',
    'ارومیه': '#f59e0b',
    'افسریه': '#ec4899',
    'بدون شعبه': '#94a3b8',
}
AFSARIYEH_CODE = 'afsariyeh'
AFSARIYEH_LABEL = 'افسریه'
DEPOSIT_KIND = 'call_center_deposit'


def _finance_branch_name():
    return Case(
        When(raw_data__payment_kind=DEPOSIT_KIND, then=Value(AFSARIYEH_LABEL)),
        default='branch__name', output_field=CharField(),
    )


def _finance_branch_key():
    return Case(
        When(raw_data__payment_kind=DEPOSIT_KIND, then=Value(AFSARIYEH_CODE)),
        default=Cast('branch_id', output_field=CharField()), output_field=CharField(),
    )


FALLBACK_CHART_COLORS = ('#22d3ee', '#a3e635', '#f97316', '#c084fc', '#f43f5e')
SOURCE_COLORS = {
    'link': '#10d39a',
    'panel': '#2f8cff',
    'import': '#8b5cf6',
    'api': '#f59e0b',
    'direct': '#ec4899',
}
SERVICE_COLORS = {
    'device_package': '#3b82f6',
    'daya_package': '#a855f7',
    'lipolytic': '#22d3ee',
    'skin': '#ec4899',
    'other': '#94a3b8',
}


def _conic_gradient(rows, total, fallback='#173044'):
    """Return a real multi-segment conic gradient matching legend row colors."""
    total_value=float(total or 0)
    if total_value <= 0:
        return f'conic-gradient({fallback} 0 100%)'
    cursor=0.0
    parts=[]
    for row in rows:
        value=float(row.get('total') or 0)
        if value <= 0:
            continue
        end=min(100.0, cursor + (value * 100.0 / total_value))
        parts.append(f"{row.get('color') or fallback} {cursor:.2f}% {end:.2f}%")
        cursor=end
    if cursor < 100:
        parts.append(f'{fallback} {cursor:.2f}% 100%')
    return 'conic-gradient(' + ','.join(parts) + ')'


def _effective_service_q(code):
    """Analytics-only fallback for legacy rows with blank sale_reason.

    We never rewrite historical finance data here. Explicit sale_reason wins;
    only rows whose category is blank are inferred from an explicit service/
    description mention of Daya.
    """
    if code != 'daya_package':
        return Q(sale_reason=code)
    return (
        Q(sale_reason='daya_package')
        | (
            Q(sale_reason='')
            & (
                Q(service__icontains='دایا')
                | Q(service__icontains='daya')
                | Q(description__icontains='دایا')
                | Q(description__icontains='daya')
            )
        )
    )


def _aware_start(day):
    return timezone.make_aware(datetime.combine(day, time.min))


def _period_bounds(day, period):
    start_day, end_day, label = period_days(day, period)
    return _aware_start(start_day), _aware_start(end_day), label


def _pct(value, total):
    if not total:
        return 0
    return max(0, min(100, round(float(value or ZERO) * 100 / float(total))))


def _money(value):
    return value or ZERO


def _million_toman_display(value):
    millions = Decimal(str(value or 0)) / Decimal('10000000')
    rendered = f'{millions.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP):f}'.rstrip('0').rstrip('.')
    return rendered or '0'


def _app_revenue_snapshot(day, branch=None, afsariyeh_only=False, *,
                          queryset=None, start=None, end=None, period_label=None):
    """Manual approved receipts, using the report's exact scope when supplied.

    Direct callers retain the historical selected-month default. The dashboard
    passes its already-filtered approved queryset and explicit report bounds.
    """
    if start is None or end is None:
        start, end, default_label = _period_bounds(day, 'month')
        period_label = period_label or default_label
    if queryset is None:
        queryset = FinancialTransaction.objects.filter(
            review_status='approved', entry_type='inc',
            occurred_at__gte=start, occurred_at__lt=end,
        )
        if branch:
            queryset = queryset.filter(branch=branch)
        if afsariyeh_only:
            queryset = queryset.filter(raw_data__payment_kind=DEPOSIT_KIND)
    qs = queryset.filter(source='manual')
    grouped = list(qs.annotate(
        finance_branch_name=_finance_branch_name(),
        record_day=TruncDate('occurred_at', tzinfo=timezone.get_current_timezone()),
    ).values('finance_branch_name', 'record_day').annotate(
        total=Sum('amount'), count=Count('id'),
    ).order_by('record_day', 'finance_branch_name'))
    totals, date_values, record_count = {}, {}, 0
    for row in grouped:
        name = row['finance_branch_name'] or 'بدون شعبه'
        record_day = row['record_day']
        amount = _money(row['total'])
        totals[name] = totals.get(name, ZERO) + amount
        day_values = date_values.setdefault(record_day, {})
        day_values[name] = day_values.get(name, ZERO) + amount
        record_count += row['count']
    grand_total = sum(totals.values(), ZERO)
    max_total = max(totals.values(), default=ZERO) or Decimal('1')
    branches = []
    for idx, (name, total) in enumerate(sorted(totals.items(), key=lambda row: row[1], reverse=True)):
        branches.append({
            'name': name, 'total': total, 'total_display': _million_toman_display(total),
            'pct': round(float(total * 100 / grand_total), 1) if grand_total else 0,
            'relative': round(float(total * 100 / max_total), 1),
            'color': BRANCH_PALETTE.get(name, FALLBACK_CHART_COLORS[idx % len(FALLBACK_CHART_COLORS)]),
        })
    timeline, cursor = [], start.date()
    today = timezone.localdate()
    while cursor < end.date():
        timeline.append({
            'date': cursor.isoformat(), 'label': jalali_label(cursor)[5:],
            'values': date_values.get(cursor, {}), 'is_future': cursor > today,
            'has_records': cursor in date_values,
        })
        cursor += timedelta(days=1)
    return {
        'available': bool(record_count), 'grand_total': grand_total,
        'grand_total_display': _million_toman_display(grand_total),
        'branches': branches, 'timeline': timeline,
        'chart_data': {'branches': branches, 'timeline': timeline},
        'record_count': record_count, 'period_label': period_label or '',
        'start_label': jalali_label(start.date()),
        'end_label': jalali_label(end.date() - timedelta(days=1)),
        'source_label': 'دریافت تأییدشده ثبت‌شده در App',
    }


def _transaction_source(source):
    recorded_lead = Q(
        appointment__lead__isnull=True, raw_data__has_key='payment_kind', raw_data__payment_kind=DEPOSIT_KIND,
    )
    if source == 'direct':
        return Q(appointment__isnull=True) & ~(recorded_lead & Q(raw_data__has_key='lead_source'))
    return Q(appointment__lead__source=source) | (recorded_lead & Q(raw_data__lead_source=source))


def _apply_transaction_filters(qs, branch, flower_id, source, service):
    if branch:
        qs = qs.filter(branch=branch)
    if flower_id:
        qs = qs.exclude(sale_reason='skin_care')
        # Use the stored owner first; legacy appointment receipts can derive the
        # immutable first-booking owner without altering finance records.
        qs = qs.filter(
            Q(call_center_owner_id=flower_id)
            | Q(
                call_center_owner_id__isnull=True,
                appointment__lead__first_appointment_by_id=flower_id,
            )
        )
    if source:
        qs = qs.filter(_transaction_source(source))
    if service:
        qs = qs.filter(_effective_service_q(service))
    return qs


PAYMENT_COLORS = ('#23c7bb', '#638bff', '#ad7bf5', '#f7b34b', '#ed779f', '#69d88f', '#45a8de')
PAYMENT_CHANNEL_COLORS = {
    'CC G': '#23c7bb', 'Pos H': '#638bff', 'Pos S': '#ad7bf5',
    'LINK': '#f7b34b', 'CC S': '#ed779f', 'CC P': '#69d88f',
    'CC D': '#45a8de', 'Cash': '#23c7bb', 'Bank Transfer': '#c084fc',
    'POS': '#8496ae', 'CC': '#8496ae', 'TRANSFER': '#8496ae',
}
PAYMENT_FAMILIES = {
    'CC G': 0,
    'Pos H': 1, 'Pos S': 1, 'POS': 1,
    'CC S': 2, 'CC P': 2, 'CC D': 2, 'CC': 2,
    'Bank Transfer': 2, 'TRANSFER': 2,
    'LINK': 3, 'Cash': 4,
}
# Stable display slots for supported payment methods. Legacy unresolved
# destinations are only shown when a record exists; they are not valid
# destinations for new payments.
FIXED_PAYMENT_CARD_CODES = (
    'CC G', 'Pos H', 'Pos S', 'CC S', 'CC P', 'CC D',
    'LINK', 'Cash',
)
RECEPTION_BRANCH_NAMES = ('نیاوران', 'پونک', 'اصفهان')
FIXED_APP_BRANCH_NAMES = (*RECEPTION_BRANCH_NAMES, 'کال‌سنتر')

PAYMENT_UNRESOLVED = {
    'POS': 'نوع S یا H در اطلاعات این دریافت مشخص نشده است؛ برای مشاهده ثبت‌ها کلیک کنید.',
    'CC': 'مقصد S، P، G یا D در اطلاعات این دریافت مشخص نشده است؛ برای مشاهده ثبت‌ها کلیک کنید.',
    'Bank Transfer': 'حواله بانکی ثبت شده اما مقصد CC مشخص نیست؛ برای مشاهده ثبت‌ها کلیک کنید.',
    'TRANSFER': 'انتقال ثبت شده اما مقصد CC مشخص نیست؛ برای مشاهده ثبت‌ها کلیک کنید.',
}

LEGACY_TRANSFER_DISPLAY_LABELS = {
    'Bank Transfer': 'CC · حواله با مقصد نامشخص',
    'TRANSFER': 'CC · انتقال با مقصد نامشخص',
}


@register.filter
def finance_payment_label(value):
    code = _canonical_payment(value)
    return PAYMENT_LABELS.get(code, code) or 'روش نامشخص'


register.filter('finance_payment_code', _canonical_payment)


def _payment_rows(queryset, total, pin_company=True):
    grouped = list(queryset.annotate(payment_channel=_payment_channel()).values(
        'payment_channel',
    ).annotate(total=Sum('amount'), count=Count('id')).order_by('-total', 'payment_channel'))
    if pin_company and not any(row['payment_channel'] == 'CC G' for row in grouped):
        grouped.insert(0, {'payment_channel': 'CC G', 'total': ZERO, 'count': 0})
    # Keep each method family together. Generic legacy POS/CC records belong
    # beside that family's qualified rows, without inventing a destination.
    grouped.sort(key=lambda row: (
        PAYMENT_FAMILIES.get(row['payment_channel'], 6),
        row['payment_channel'] in PAYMENT_UNRESOLVED,
        -(row['total'] or ZERO), row['payment_channel'] or '',
    ))
    highest = max((row['total'] or ZERO for row in grouped), default=ZERO)
    result = []
    for idx, row in enumerate(grouped):
        code = row['payment_channel'] or ''
        amount = _money(row['total'])
        result.append({
            'code': code, 'label': LEGACY_TRANSFER_DISPLAY_LABELS.get(code, finance_payment_label(code)),
            'total': amount, 'count': row['count'], 'is_zero': amount == ZERO,
            'is_unresolved': code in PAYMENT_UNRESOLVED,
            'detail': PAYMENT_UNRESOLVED.get(code, ''),
            'pct': round(float(amount * 100 / total), 1) if total else 0,
            'relative': _pct(amount, highest),
            'color': PAYMENT_CHANNEL_COLORS.get(code, PAYMENT_COLORS[idx % len(PAYMENT_COLORS)]),
        })
    return result


def _fixed_payment_card_rows(rows):
    """Fill zero slots for display only; no new transactions or totals."""
    by_code = {row['code']: row for row in rows}
    for code in FIXED_PAYMENT_CARD_CODES:
        if code not in by_code:
            by_code[code] = {
                'code': code, 'label': finance_payment_label(code),
                'total': ZERO, 'count': 0, 'is_zero': True,
                'is_unresolved': False, 'detail': '',
                'pct': 0, 'relative': 0, 'color': PAYMENT_CHANNEL_COLORS[code],
            }
    order = {code: index for index, code in enumerate(FIXED_PAYMENT_CARD_CODES)}
    return sorted(by_code.values(), key=lambda row: (
        PAYMENT_FAMILIES.get(row['code'], 6),
        row['is_unresolved'], order.get(row['code'], len(order)), row['code'],
    ))


def _fixed_app_card_branches(snapshot, call_center_aliases):
    """Fixed branch slots, retaining real receipts from any additional units."""
    grouped = {}
    for row in snapshot['branches']:
        name = 'کال‌سنتر' if row['name'] in call_center_aliases else row['name']
        grouped[name] = grouped.get(name, ZERO) + row['total']
    names = list(FIXED_APP_BRANCH_NAMES)
    names.extend(sorted(set(grouped) - set(names)))
    highest = max(grouped.values(), default=ZERO) or Decimal('1')
    total = snapshot['grand_total']
    return [
        {
            'name': name, 'total': grouped.get(name, ZERO),
            'total_display': _million_toman_display(grouped.get(name, ZERO)),
            'pct': round(float(grouped.get(name, ZERO) * 100 / total), 1) if total else 0,
            'relative': round(float(max(ZERO, grouped.get(name, ZERO)) * 100 / highest), 1)
                        if highest > ZERO else 0,
            'color': BRANCH_PALETTE.get('افسریه' if name == 'کال‌سنتر' else name,
                                        FALLBACK_CHART_COLORS[idx % len(FALLBACK_CHART_COLORS)]),
        }
        for idx, name in enumerate(names)
    ]


def _branch_rows(queryset, total):
    rows = list(queryset.annotate(
        finance_branch_name=_finance_branch_name(), finance_branch_key=_finance_branch_key(),
    ).values('finance_branch_name', 'finance_branch_key').annotate(
        total=Sum('amount'), count=Count('id'),
    ).order_by('-total', 'finance_branch_name', 'finance_branch_key'))
    for idx, row in enumerate(rows):
        row['total'] = _money(row['total'])
        row['pct'] = _pct(row['total'], total)
        row['label'] = row['finance_branch_name'] or 'بدون شعبه'
        row['key'] = row['finance_branch_key'] if row['finance_branch_key'] is not None else 'unassigned'
        row['color'] = BRANCH_PALETTE.get(row['label'], FALLBACK_CHART_COLORS[idx % len(FALLBACK_CHART_COLORS)])
    return rows


def _report_url(request, **changes):
    params = request.GET.copy() if request is not None else QueryDict('', mutable=True)
    for key, value in changes.items():
        if value is None or value == '':
            params.pop(key, None)
        else:
            params[key] = str(value)
    return '/finance/?' + params.urlencode() + '#finance-ledger'


def _growth(current, previous):
    return {
        'delta': current - previous,
        'percent_change': ((current - previous) * 100 / abs(previous)).quantize(Decimal('0.1')) if previous else None,
        'baseline_zero': previous == ZERO,
    }


def receipt_report_context(request, selected=None):
    """Validated shared receipt scope for the full report and its live cards.

    The returned queryset has no date bound so the full report can also use it
    for an independent comparison. No summary/ledger-only query parameters can
    widen the financial or manager scope.
    """
    params = request.GET if request is not None else {}
    user = getattr(request, 'user', None)
    scope = resolve_reporting_scope(params, selected)
    errors = list(scope['report_errors'])
    scope_valid = scope['valid']

    role = getattr(getattr(user, 'profile', None), 'role', '')
    branch = None
    requested_branch = str(params.get('branch') or '').translate(LATIN_DIGITS)
    if role == 'manager':
        branch = getattr(user.profile, 'branch', None)
        if branch is None:
            scope_valid = False
            errors.append('برای مشاهده گزارش، شعبه مدیر باید مشخص باشد.')
    elif requested_branch.isdigit():
        branch = Branch.objects.filter(pk=int(requested_branch), is_active=True).first()
        if branch is None:
            scope_valid = False
            errors.append('شعبه انتخاب‌شده یافت نشد.')
    elif requested_branch and requested_branch != AFSARIYEH_CODE:
        scope_valid = False
        errors.append('شعبه انتخاب‌شده معتبر نیست.')
    afsariyeh_only = requested_branch == AFSARIYEH_CODE and role != 'manager'

    flower_raw = str(params.get('flower') or '').translate(LATIN_DIGITS)
    flower_id = int(flower_raw) if flower_raw.isdigit() else None
    if flower_raw and flower_id is None:
        scope_valid = False
        errors.append('گل انتخاب‌شده معتبر نیست.')
    source = params.get('source') or ''
    valid_sources = {code for code, _ in ReferralLead.SOURCE} | {'direct'}
    if source not in valid_sources:
        if source:
            scope_valid = False
            errors.append('منشأ لید انتخاب‌شده معتبر نیست.')
        source = ''
    service = params.get('service') or ''
    valid_services = {code for code, _ in FinancialTransaction.SALE_REASON}
    if service not in valid_services:
        if service:
            scope_valid = False
            errors.append('خدمت انتخاب‌شده معتبر نیست.')
        service = ''
    payment_method = _canonical_payment(params.get('payment_method'))

    qs = FinancialTransaction.objects.filter(entry_type='inc')
    if not scope_valid:
        qs = qs.none()
    else:
        qs = _apply_transaction_filters(qs, branch, None if settings.CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED else flower_id, source, service)
        if afsariyeh_only:
            qs = qs.filter(raw_data__payment_kind=DEPOSIT_KIND)
        if payment_method:
            qs = qs.filter(_payment_q(payment_method))
    return {
        'scope': scope, 'scope_valid': scope_valid, 'errors': errors,
        'branch': branch, 'afsariyeh_only': afsariyeh_only,
        'flower_id': flower_id, 'source': source, 'service': service,
        'payment_method': payment_method, 'valid_services': valid_services,
        'receipts': qs,
    }


def receipt_summary_totals(queryset):
    """One aggregate query, with mutually exclusive active receipt states."""
    values = queryset.aggregate(
        approved_total=Sum('amount', filter=Q(review_status='approved')),
        approved_count=Count('id', filter=Q(review_status='approved')),
        pending_total=Sum('amount', filter=Q(review_status='pending')),
        pending_count=Count('id', filter=Q(review_status='pending')),
        correction_total=Sum('amount', filter=Q(review_status='needs_correction')),
        correction_count=Count('id', filter=Q(review_status='needs_correction')),
        row_count=Count('id'), latest_id=Max('id'),
        latest_synced=Max('synced_at'), latest_reviewed=Max('reviewed_at'),
    )
    for key in ('approved_total', 'pending_total', 'correction_total'):
        values[key] = _money(values[key])
    values['unapproved_total'] = values['pending_total'] + values['correction_total']
    values['unapproved_count'] = values['pending_count'] + values['correction_count']
    values['average'] = values['approved_total'] / values['approved_count'] if values['approved_count'] else ZERO
    # These aggregate values contain no patient names or receipt details. The
    # fingerprint lets an open page detect registration, review and corrections
    # without loading the full report or rewriting historical transactions.
    values['revision'] = hashlib.sha256(json.dumps(
        values, sort_keys=True, default=str, separators=(',', ':'),
    ).encode('utf-8')).hexdigest()
    return values


def finance_live_summary(request):
    resolved = receipt_report_context(request)
    scope = resolved['scope']
    receipts = reportable_income_rows(resolved['receipts'].filter(
        occurred_at__gte=scope['start'], occurred_at__lt=scope['end'],
    ))
    if resolved['scope_valid'] and settings.CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED and resolved['flower_id']:
        receipts=receipts.annotate(verified_owner_id=effective_owner_expression(scope['start'],scope['end'])).filter(verified_owner_id=resolved['flower_id'])
    values = receipt_summary_totals(receipts)
    now = timezone.now()
    payload = {
        'ok': resolved['scope_valid'], 'scope_valid': resolved['scope_valid'],
        'generated_at': now.isoformat(), 'revision': values['revision'],
        'errors': resolved['errors'],
        'date_value': scope['date_value'], 'range_label': scope['range_label'],
        'totals': {
            'approved_amount': _million_toman_display(values['approved_total']),
            'approved_count': values['approved_count'],
            'unapproved_amount': _million_toman_display(values['unapproved_total']),
            'unapproved_count': values['unapproved_count'],
            'average_amount': _million_toman_display(values['average']),
            'pending_count': values['pending_count'],
            'correction_count': values['correction_count'],
        },
    }
    # Keep attendance out of the financial revision and the default single-query summary.
    if resolved['scope_valid'] and request.GET.get('presence') == '1':
        payload['presence'] = finance_presence(request, now, RECEPTION_BRANCH_NAMES)
    return payload


@register.simple_tag(takes_context=True)
def finance_intelligence(context):
    if context.get('finance_report') is not None:
        return context['finance_report']
    request = context.get('request')
    params = request.GET if request is not None else {}
    resolved = receipt_report_context(request, context.get('selected'))
    scope = resolved['scope']
    day, period = scope['day'], scope['period']
    start, end, period_label = scope['start'], scope['end'], scope['label']
    errors, scope_valid = resolved['errors'], resolved['scope_valid']
    branch, afsariyeh_only = resolved['branch'], resolved['afsariyeh_only']
    flower_id, source, service = resolved['flower_id'], resolved['source'], resolved['service']
    payment_method, valid_services = resolved['payment_method'], resolved['valid_services']

    def scoped_receipts(scope_start, scope_end):
        qs=resolved['receipts'].filter(occurred_at__gte=scope_start, occurred_at__lt=scope_end)
        if scope_valid and settings.CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED and flower_id:
            qs=qs.annotate(verified_owner_id=effective_owner_expression(scope_start,scope_end)).filter(
                Q(verified_owner_id=flower_id) | (archived_income_q() & Q(
                    flower_attribution_decision__flower_id=flower_id,
                    flower_attribution_decision__status='approved',
                ))
            )
        return qs

    all_scoped = scoped_receipts(start, end)
    scoped = reportable_income_rows(all_scoped)
    income = scoped.filter(review_status='approved')
    summary_totals = receipt_summary_totals(scoped)
    total, count = summary_totals['approved_total'], summary_totals['approved_count']
    pending_total, pending_count = summary_totals['pending_total'], summary_totals['pending_count']
    correction_total, correction_count = summary_totals['correction_total'], summary_totals['correction_count']
    registered_total, registered_count = total + pending_total, count + pending_count
    avg_invoice = summary_totals['average']

    # Leads and appointments use the same visible dimensions where the relation exists.
    leads = ReferralLead.objects.filter(created_at__gte=start, created_at__lt=end)
    if source and source != 'direct':
        leads = leads.filter(source=source)
    if flower_id:
        leads = leads.filter(first_appointment_by_id=flower_id)
    if branch:
        leads = leads.filter(appointments__branch=branch).distinct()
    funnel_available = scope_valid and not (service or payment_method or afsariyeh_only)
    if not funnel_available:
        leads = leads.none()
    lead_count = leads.count() if source != 'direct' else 0

    appointments = VisitAppointment.objects.filter(
        appointment_date__gte=start.date(), appointment_date__lt=end.date(),
    )
    if branch:
        appointments = appointments.filter(branch=branch)
    if flower_id:
        appointments = appointments.filter(Q(lead__first_appointment_by_id=flower_id) | Q(created_by_id=flower_id))
    if source and source != 'direct':
        appointments = appointments.filter(lead__source=source)
    if not funnel_available:
        appointments = appointments.none()
    appointment_count = appointments.count()
    visit_count = appointments.filter(status__in=('arrived', 'completed')).count()
    conversion = round((registered_count * 100 / lead_count), 1) if lead_count else 0
    revenue_per_lead = (total / lead_count) if lead_count else ZERO

    # One aggregate for daily points, retaining the exact primary report scope.
    day_rows = list(income.annotate(record_day=TruncDate(
        'occurred_at', tzinfo=timezone.get_current_timezone(),
    )).values('record_day').annotate(amount=Sum('amount'), count=Count('id')).order_by('record_day'))
    day_values = {row['record_day']: row for row in day_rows}
    trend, cursor = [], start.date()
    trend_max = max((_money(row['amount']) for row in day_rows), default=ZERO) or Decimal('1')
    while cursor < end.date():
        row = day_values.get(cursor, {})
        amount = _money(row.get('amount'))
        trend.append({'date': cursor, 'amount': amount, 'count': row.get('count', 0),
                      'height': _pct(amount, trend_max), 'is_future': cursor > timezone.localdate()})
        cursor += timedelta(days=1)

    branch_rows = _branch_rows(income, total)
    branch_donut = branch_rows[0]['pct'] if branch_rows else 0
    branch_gradient = _conic_gradient(branch_rows, total)

    # The compact branch card has four stable slots, even with zero receipts.
    # The former Afsariyeh deposit channel is presented as Call Center here
    # only; transaction branches and other finance reports stay unchanged.
    chart_branches=(
        ('نیاوران', BRANCH_PALETTE['نیاوران']),
        ('پونک', BRANCH_PALETTE['پونک']),
        ('اصفهان', BRANCH_PALETTE['اصفهان']),
        ('کال‌سنتر', BRANCH_PALETTE['افسریه']),
    )
    call_center_aliases={'افسریه','کال‌سنتر','کال سنتر','کالسنتر'}
    branch_chart_amounts={name:ZERO for name,_ in chart_branches}
    other_branch_total=ZERO
    for row in branch_rows:
        name=row['label']
        key='کال‌سنتر' if name in call_center_aliases else name
        if key in branch_chart_amounts:
            branch_chart_amounts[key]+=row['total']
        else:
            other_branch_total+=row['total']
    max_chart_amount=max(branch_chart_amounts.values()) or Decimal('1')
    branch_chart_rows=[
        {
            'label':name, 'total':branch_chart_amounts[name], 'color':color,
            'pct':_pct(branch_chart_amounts[name],total),
            'height': 100 * max(ZERO, branch_chart_amounts[name]) / max_chart_amount,
        }
        for name,color in chart_branches
    ]

    # Lead source distribution for approved income.
    source_rows = []
    source_defs = list(ReferralLead.SOURCE) + [('direct', 'مراجعه مستقیم')]
    for idx, (code, label) in enumerate(source_defs):
        sq = income.filter(_transaction_source(code))
        amount = _money(sq.aggregate(v=Sum('amount'))['v'])
        if amount or (source == code):
            source_rows.append({
                'code': code, 'label': label, 'total': amount,
                'pct': _pct(amount, total),
                'color': SOURCE_COLORS.get(code, FALLBACK_CHART_COLORS[idx % len(FALLBACK_CHART_COLORS)]),
            })
    source_rows.sort(key=lambda x: x['total'], reverse=True)
    source_donut = source_rows[0]['pct'] if source_rows else 0
    source_gradient = _conic_gradient(source_rows, total)

    # Payment rows use the same approved receipts and canonical legacy aliases.
    payment_method_rows = _payment_rows(income, total)

    # Service distribution. Keep all configured categories visible so a zero
    # clearly means "not recorded" rather than "missing from the system".
    service_rows = []
    for code, label in FinancialTransaction.SALE_REASON:
        sq = income.filter(_effective_service_q(code))
        amount = _money(sq.aggregate(v=Sum('amount'))['v'])
        service_rows.append({
            'code': code, 'label': label, 'total': amount, 'pct': _pct(amount, total),
            'color': SERVICE_COLORS.get(code, '#94a3b8'),
        })
    service_rows.sort(key=lambda x: (x['total'], x['code'] == 'daya_package'), reverse=True)
    uncategorized_count = income.filter(sale_reason='').exclude(
        Q(service__icontains='دایا') | Q(service__icontains='daya')
        | Q(description__icontains='دایا') | Q(description__icontains='daya')
    ).count()

    # Matrix uses exactly the approved revenue shown in the finance KPI, with
    # the same branch, flower, source, service and period filters. Reports never
    # write attribution into historical receipts.
    matrix_base = income.annotate(
        effective_flower_id=effective_owner_expression(start,end) if scope_valid else Value(None,output_field=IntegerField()),
        finance_branch_key=_finance_branch_key(),
    )
    matrix_grouped = list(
        matrix_base.values('effective_flower_id', 'finance_branch_key')
        .annotate(total=Sum('amount')).order_by()
    )
    matrix_values = {
        (r['effective_flower_id'], r['finance_branch_key']): _money(r['total'])
        for r in matrix_grouped
    }
    eligible=Q(role='call_center')
    arghavan_id=finance_arghavan_id() if scope_valid else None
    if arghavan_id is not None: eligible |= Q(user_id=arghavan_id)
    active_flowers = list(EmployeeProfile.objects.filter(
        eligible, is_active=True, user__is_active=True,
    ).select_related('user').order_by('user__first_name', 'user__last_name')) if scope_valid else []
    grouped_owner_ids = {
        r['effective_flower_id'] for r in matrix_grouped
        if r['effective_flower_id'] is not None
    }
    historical_flowers = list(EmployeeProfile.objects.filter(
        role='call_center', user_id__in=grouped_owner_ids,
    ).exclude(user_id__in=[f.user_id for f in active_flowers])
     .select_related('user').order_by('user__first_name', 'user__last_name'))
    flowers = active_flowers + historical_flowers
    if flower_id:
        flowers = [f for f in flowers if f.user_id == flower_id]
    known_flower_ids = {f.user_id for f in flowers}
    branches = list(Branch.objects.filter(
        Q(is_active=True) | Q(pk__in=income.values('branch_id'))
    ).distinct().order_by('name')) if scope_valid else []
    if branch:
        branches = [b for b in branches if b.pk == branch.pk]
    if any(row['finance_branch_key'] == AFSARIYEH_CODE for row in matrix_grouped):
        from types import SimpleNamespace
        branches.append(SimpleNamespace(pk=AFSARIYEH_CODE, name=AFSARIYEH_LABEL))
    if any(row['finance_branch_key'] is None for row in matrix_grouped):
        from types import SimpleNamespace
        branches.append(SimpleNamespace(pk=None, name='بدون شعبه'))

    matrix_rows = []
    for flower in flowers:
        cells = []
        row_total = ZERO
        for b in branches:
            val = matrix_values.get((flower.user_id, str(b.pk) if b.pk is not None else None), ZERO)
            row_total += val
            cells.append({'branch': b, 'total': val})
        matrix_rows.append({
            'flower': flower, 'cells': cells, 'total': row_total,
            'historical': not (flower.is_active and flower.user.is_active),
        })

    # Any receipt not tied to an eligible call-center operator is explicitly
    # reconciled, instead of making real income vanish into zero-only cells.
    unassigned_by_branch = {}
    for (owner_id, branch_id), amount in matrix_values.items():
        if owner_id not in known_flower_ids:
            unassigned_by_branch[branch_id] = (
                unassigned_by_branch.get(branch_id, ZERO) + amount
            )
    matrix_unassigned_cells = [
        {'branch': b, 'total': unassigned_by_branch.get(str(b.pk) if b.pk is not None else None, ZERO)}
        for b in branches
    ]
    matrix_unassigned_total = sum(
        (c['total'] for c in matrix_unassigned_cells), ZERO,
    )
    matrix_attributed_total = sum(
        (r['total'] for r in matrix_rows), ZERO,
    )
    matrix_total_cells = [
        {'branch': b, 'total': sum(
            (r['cells'][idx]['total'] for r in matrix_rows), ZERO,
        ) + matrix_unassigned_cells[idx]['total']}
        for idx, b in enumerate(branches)
    ]
    matrix_reconciled_total = matrix_attributed_total + matrix_unassigned_total

    # Alerts focus on exceptions and concentration, not generic prose.
    alerts = []
    top_tx = income.order_by('-amount').first()
    if top_tx and total and _pct(top_tx.amount, total) >= 70 and count > 1:
        alerts.append({'level': 'warn', 'text': f'{_pct(top_tx.amount, total)}٪ درآمد این بازه از یک تراکنش تأمین شده؛ تمرکز فروش بالاست.'})
    if branch_rows and branch_rows[0]['pct'] >= 90 and len(branch_rows) > 1:
        alerts.append({'level': 'info', 'text': f"{branch_rows[0]['pct']}٪ درآمد مربوط به شعبه {branch_rows[0]['label']} است."})
    direct_amount = next((x['total'] for x in source_rows if x['code'] == 'direct'), ZERO)
    direct_pct = _pct(direct_amount, total)
    if direct_pct >= 60 and total:
        alerts.append({'level': 'warn', 'text': f'{direct_pct}٪ فروش به مراجعه مستقیم نسبت داده شده؛ کیفیت ثبت منشأ لید بررسی شود.'})
    if not alerts:
        alerts.append({'level': 'ok', 'text': 'در داده‌های این بازه تمرکز یا ناهنجاری برجسته‌ای دیده نشد.'})

    # Every drilldown starts from the same scoped income records. Ledger-only
    # dimensions narrow the exact constituent rows without changing the totals.
    reset_ledger = {
        'ledger_page': 1, 'ledger_source': None, 'ledger_branch': None,
        'ledger_branch_label': None, 'ledger_branch_group': None,
        'ledger_payment': None, 'ledger_service': None, 'ledger_registered': None, 'ledger_flower_pending': None,
    }
    approved_url = _report_url(request, **reset_ledger, ledger='approved')
    unapproved_url = _report_url(request, **reset_ledger, ledger='unapproved')
    pending_url = _report_url(request, **reset_ledger, ledger='pending')
    correction_url = _report_url(request, **reset_ledger, ledger='correction')
    manual_url = _report_url(request, **{**reset_ledger, 'ledger_source': 'manual'}, ledger='approved')
    for row in branch_rows:
        row['url'] = _report_url(request, **{**reset_ledger, 'ledger_branch': row['key']}, ledger='approved')
    for row in branch_chart_rows:
        extra = {'ledger_branch_group': 'call_center'} if row['label'] == 'کال‌سنتر' else {'ledger_branch_label': row['label']}
        row['url'] = _report_url(request, **{**reset_ledger, **extra}, ledger='approved')
    payment_card_rows = _fixed_payment_card_rows(payment_method_rows)
    for row in payment_card_rows:
        row['url'] = _report_url(request, **{**reset_ledger, 'ledger_payment': row['code'] or '__blank__'}, ledger='approved')
    for row in service_rows:
        row['url'] = _report_url(request, **{**reset_ledger, 'ledger_service': row['code']}, ledger='approved')

    comparison = dict(scope['comparison'])
    comparison.update(total=ZERO, count=0, average=ZERO, delta=ZERO,
                      percent_change=None, baseline_zero=True, branch_rows=[], payment_rows=[])
    if not scope_valid:
        comparison['valid'] = False
    if comparison['enabled'] and comparison['valid']:
        previous = reportable_income_rows(scoped_receipts(comparison['start'], comparison['end'])).filter(review_status='approved')
        previous_total = _money(previous.aggregate(v=Sum('amount'))['v'])
        previous_count = previous.count()
        comparison.update(total=previous_total, count=previous_count,
                          average=previous_total / previous_count if previous_count else ZERO,
                          **_growth(total, previous_total))
        previous_branches = {row['key']: row for row in _branch_rows(previous, previous_total)}
        current_branches = {row['key']: row for row in branch_rows}
        for key in sorted(set(previous_branches) | set(current_branches)):
            current_row, previous_row = current_branches.get(key, {}), previous_branches.get(key, {})
            descriptor = current_row or previous_row
            current_amount, previous_amount = current_row.get('total', ZERO), previous_row.get('total', ZERO)
            comparison['branch_rows'].append({
                'key': key, 'label': descriptor['label'], 'color': descriptor['color'],
                'current_total': current_amount, 'previous_total': previous_amount,
                'current_count': current_row.get('count', 0), 'previous_count': previous_row.get('count', 0),
                'url': _report_url(request, **{**reset_ledger, 'ledger_branch': key}, ledger='approved'),
                **_growth(current_amount, previous_amount),
            })
        comparison['branch_rows'].sort(key=lambda row: (row['current_total'], row['previous_total']), reverse=True)
        old_payments = {row['code']: row for row in _payment_rows(previous, previous_total)}
        current_payments = {row['code']: row for row in payment_method_rows}
        for code in sorted(set(old_payments) | set(current_payments)):
            current_row, previous_row = current_payments.get(code, {}), old_payments.get(code, {})
            descriptor = current_row or previous_row
            current_amount, previous_amount = current_row.get('total', ZERO), previous_row.get('total', ZERO)
            comparison['payment_rows'].append({
                'code': code, 'label': descriptor['label'], 'color': descriptor['color'],
                'current_total': current_amount, 'previous_total': previous_amount,
                'url': _report_url(request, **{**reset_ledger, 'ledger_payment': code or '__blank__'}, ledger='approved'),
                **_growth(current_amount, previous_amount),
            })
        comparison['unequal_days'] = comparison['day_count'] != scope['day_count']

    # Archive and active ledger share exactly the same scope and drilldowns.
    ledger_base = all_scoped
    ledger_filters = []
    if params.get('ledger_flower_pending') == '1':
        ledger_base=ledger_base.filter(flower_attribution_decision__status='pending')
        ledger_filters.append('انتساب‌های در انتظار تأیید')
    if params.get('ledger_registered') == '1':
        ledger_base = ledger_base.filter(review_status__in=('pending', 'approved'))
        ledger_filters.append('ثبت‌های تأییدشده و در انتظار تأیید')
    if params.get('ledger_source') == 'manual':
        ledger_base = ledger_base.filter(source='manual')
        ledger_filters.append('ثبت مالی App')
    if params.get('ledger_branch'):
        key = params['ledger_branch']
        ledger_base = ledger_base.annotate(ledger_branch_key=_finance_branch_key())
        if key == 'unassigned':
            ledger_base = ledger_base.filter(ledger_branch_key__isnull=True)
            ledger_filters.append('بدون شعبه')
        else:
            ledger_base = ledger_base.filter(ledger_branch_key=key)
            label = next((row['label'] for row in branch_rows if row['key'] == key), key)
            ledger_filters.append('شعبه گزارش: ' + label)
    if params.get('ledger_branch_label'):
        ledger_base = ledger_base.annotate(ledger_branch_name=_finance_branch_name()).filter(
            ledger_branch_name=params['ledger_branch_label'],
        )
        ledger_filters.append('شعبه گزارش: ' + params['ledger_branch_label'])
    if params.get('ledger_branch_group') == 'call_center':
        ledger_base = ledger_base.annotate(ledger_branch_name=_finance_branch_name()).filter(
            ledger_branch_name__in=call_center_aliases,
        )
        ledger_filters.append('کال‌سنتر')
    if params.get('ledger_payment'):
        code = _canonical_payment(params['ledger_payment'])
        ledger_base = ledger_base.filter(_payment_q('' if code == '__blank__' else code))
        ledger_filters.append(PAYMENT_LABELS.get(code, code) if code != '__blank__' else 'روش نامشخص')
    if params.get('ledger_service') in valid_services:
        code = params['ledger_service']
        ledger_base = ledger_base.filter(_effective_service_q(code))
        ledger_filters.append(dict(FinancialTransaction.SALE_REASON).get(code, code))

    mode = params.get('ledger') or 'all'
    status_codes = {'approved': ('approved',), 'unapproved': ('pending', 'needs_correction'),
                    'pending': ('pending',), 'correction': ('needs_correction',)}
    if mode not in {'all', 'crm_archive', *status_codes}:
        mode = 'all'
    archive_base = archived_income_rows(ledger_base)
    active_base = reportable_income_rows(ledger_base)
    archive_totals = archive_base.aggregate(total=Sum('amount'), count=Count('pk'))
    ledger_modes = []
    for code, label in [('all', 'همه دریافت‌های درآمد'), ('approved', 'تأییدشده'),
                        ('unapproved', 'تأییدنشده'), ('pending', 'در انتظار تأیید'),
                        ('correction', 'نیازمند اصلاح'), ('crm_archive', 'بایگانی CRM · خارج از درآمد')]:
        rows = archive_base if code == 'crm_archive' else (
            active_base if code == 'all' else active_base.filter(review_status__in=status_codes[code])
        )
        ledger_modes.append({'code': code, 'label': label, 'count': rows.count(),
                             'url': _report_url(request, ledger=code, ledger_page=1)})
    ledger_query = archive_base if mode == 'crm_archive' else (
        active_base if mode == 'all' else active_base.filter(review_status__in=status_codes[mode])
    )
    ledger_total = _money(ledger_query.aggregate(v=Sum('amount'))['v'])
    ledger_query = ledger_query.select_related(
        'branch', 'recorded_by', 'call_center_owner', 'appointment__lead__group',
    ).order_by('-occurred_at', '-id')
    paginator = Paginator(ledger_query, 60)
    page = paginator.get_page(str(params.get('ledger_page') or '1').translate(LATIN_DIGITS))
    ledger = {
        'mode': mode, 'modes': ledger_modes, 'total_count': paginator.count,
        'archive_count': archive_totals['count'], 'archive_total': _money(archive_totals['total']),
        'page': page.number, 'num_pages': paginator.num_pages, 'total': ledger_total,
        'has_previous': page.has_previous(), 'has_next': page.has_next(),
        'previous_url': _report_url(request, ledger_page=page.previous_page_number()) if page.has_previous() else '',
        'next_url': _report_url(request, ledger_page=page.next_page_number()) if page.has_next() else '',
        'start_index': page.start_index(), 'end_index': page.end_index(),
        'filter_label': ' · '.join(ledger_filters) or 'همان بازه و فیلترهای گزارش',
        'reset_url': _report_url(request, **reset_ledger, ledger=mode),
    }
    external_revenue = _app_revenue_snapshot(
        day, queryset=income, start=start, end=end, period_label=scope['range_label'],
    )
    for row in external_revenue['branches']:
        row['url'] = _report_url(request, **{**reset_ledger, 'ledger_source': 'manual',
                               'ledger_branch_label': row['name']}, ledger='approved')
    external_revenue['card_branches'] = _fixed_app_card_branches(
        external_revenue, call_center_aliases,
    )
    for row in external_revenue['card_branches']:
        if row['name'] == 'کال‌سنتر':
            extra = {'ledger_branch_group': 'call_center'}
        elif row['name'] == 'بدون شعبه':
            extra = {'ledger_branch': 'unassigned'}
        else:
            extra = {'ledger_branch_label': row['name']}
        row['url'] = _report_url(request, **{**reset_ledger, 'ledger_source': 'manual',
                                            **extra}, ledger='approved')
    external_revenue['url'] = manual_url
    narrative = (
        f"در بازه {scope['range_label']}، {count} ثبت دریافت تأییدشده به مبلغ "
        f"{_million_toman_display(total)} میلیون تومان وجود دارد. "
        f"{pending_count} ثبت به مبلغ {_million_toman_display(pending_total)} میلیون تومان در انتظار تأیید است."
    )
    if comparison['enabled'] and comparison['valid']:
        if comparison['baseline_zero']:
            narrative += ' مبلغ ثبت‌های تأییدشده در بازه مقایسه صفر است؛ درصد تغییر محاسبه نمی‌شود.'
        else:
            direction = 'بیشتر' if total >= comparison['total'] else 'کمتر'
            narrative += f" مبلغ تأییدشده {abs(comparison['percent_change'])}٪ از بازه مقایسه {direction} است."
    if scope_valid and archived_income_rows(all_scoped).exists():
        narrative += ' دریافت‌های بایگانی CRM از ۱۴۰۵/۱۰/۰۱ در این درآمد محاسبه نمی‌شوند.'
    if not scope_valid:
        narrative = 'برای مشاهده گزارش، خطاهای تاریخ یا دسترسی شعبه را اصلاح کنید.'
    query_values = {
        'start_date': str(params.get('start_date') or scope['start_date']),
        'end_date': str(params.get('end_date') or scope['end_date']),
        'compare_start': str(params.get('compare_start') or comparison.get('start_date', '')),
        'compare_end': str(params.get('compare_end') or comparison.get('end_date', '')),
    }

    return {
        'period': period, 'period_label': period_label, 'start': start, 'end': end,
        'branch': branch, 'flower_id': flower_id, 'source': source, 'service': service,
        'branches': Branch.objects.filter(is_active=True).order_by('name') if scope_valid else Branch.objects.none(),
        'flowers': active_flowers,
        'source_options': source_defs, 'service_options': FinancialTransaction.SALE_REASON,
        'total': total, 'count': count, 'avg_invoice': avg_invoice,
        'unapproved_total': summary_totals['unapproved_total'],
        'unapproved_count': summary_totals['unapproved_count'],
        'unapproved_url': unapproved_url, 'live_revision': summary_totals['revision'],
        'registered_total': registered_total, 'registered_count': registered_count,
        'pending_total': pending_total, 'pending_count': pending_count,
        'lead_count': lead_count, 'appointment_count': appointment_count, 'visit_count': visit_count,
        'conversion': conversion, 'revenue_per_lead': revenue_per_lead,
        'trend': trend, 'branch_rows': branch_rows, 'branch_donut': branch_donut,
        'branch_chart_rows':branch_chart_rows,'branch_chart_other_total':other_branch_total,
        'branch_gradient': branch_gradient, 'afsariyeh_only': afsariyeh_only,
        'source_rows': source_rows, 'source_donut': source_donut, 'source_gradient': source_gradient,
        'payment_method_rows': payment_method_rows,
        'payment_card_rows': payment_card_rows,
        'service_rows': service_rows, 'uncategorized_count': uncategorized_count,
        'matrix_branches': branches, 'matrix_rows': matrix_rows,
        'matrix_unassigned_cells': matrix_unassigned_cells,
        'matrix_unassigned_total': matrix_unassigned_total,
        'matrix_attributed_total': matrix_attributed_total,
        'matrix_total_cells': matrix_total_cells,
        'matrix_reconciled_total': matrix_reconciled_total,
        'alerts': alerts, 'entries': page.object_list,
        'external_revenue': external_revenue,
        'errors': errors, 'report_errors': errors, 'scope_valid': scope_valid,
        'date_value': scope['date_value'], 'start_date': scope['start_date'],
        'end_date': scope['end_date'], 'range_label': scope['range_label'],
        'day_count': scope['day_count'], 'comparison': comparison, 'query_values': query_values,
        'ledger': ledger, 'approved_url': approved_url, 'pending_url': pending_url,
        'crm_archive_url': _report_url(request, **reset_ledger, ledger='crm_archive'),
        'flower_pending_url': _report_url(request, **{**reset_ledger, 'ledger_flower_pending': '1'}, ledger='all'),
        'flower_pending_count': scoped.filter(flower_attribution_decision__status='pending').count(),
        'correction_url': correction_url, 'manual_url': manual_url,
        'registered_url': _report_url(request, **{**reset_ledger, 'ledger_registered': '1'}, ledger='all'),
        'correction_total': correction_total, 'correction_count': correction_count,
        'payment_method': payment_method,
        'payment_options': [{'code': code, 'label': label} for code, label in PAYMENT_LABELS.items()],
        'narrative': narrative, 'latest_record_at': scoped.aggregate(v=Max('occurred_at'))['v'],
        'generated_at': timezone.now(), 'funnel_available': funnel_available,
        'has_future_days': end.date() - timedelta(days=1) > timezone.localdate(),
        'skin_care_total': _money(income.filter(sale_reason='skin_care').aggregate(v=Sum('amount'))['v']),
    }
