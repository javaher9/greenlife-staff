"""Authenticated worklists and observed outcomes in the sales office."""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Case, CharField, Exists, OuterRef, Q, Value, When
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .agent_acquisition import AGENTS, acquisition
from .agent_campaigns import CODE, TAG
from .agent_worklists import PRIORITY, TEHRAN, first_call_recovery, worklists
from .all_leads_views import HAS_BOOKING, management_required
from .animated_lead_journey import receipt_leads, recorded_contact
from .call_plaque_models import LeadCallSession
from .country_workspace import scoped_queryset
from .lead_management_views import _channel_q
from .me_members_views import may_manage
from .models import AgentScanPulse, LeadFollowUpLog, ReferralLead, VisitAppointment
from .sales_target_views import _millions


# One attribution per lead. Prefer explicit campaigns/social forms over the
# website hosting those forms. This is the CRM's recorded source, not ad ROI.
CHANNELS = {
    'advertising': 'تبلیغات', 'instagram': 'اینستاگرام', 'beytoote': 'بیتوته',
    'aparat': 'آپارات', 'telegram': 'تلگرام', 'bale': 'بله', 'whatsapp': 'واتساپ',
    'youtube': 'یوتیوب', 'sms': 'پیامک', 'network': 'شبکه فروش', 'camp': 'کمپ',
    'me': 'GreenLife ME', 'campaign': 'سایر کمپین‌ها', 'website': 'وب‌سایت',
    'crm': 'CRM', 'other': 'سایر ورودی‌ها',
}


def channel_case():
    overrides = {
        'youtube': (Q(referrer__user__username='youtube-lead-source') |
                    Q(notes__icontains='[channel:youtube]') | Q(source_url__iregex=r'[?&]utm_source=youtube(&|#|$)')),
        'sms': Q(notes__icontains='[channel:sms]') | Q(source_url__iregex=r'[?&]utm_source=sms(&|#|$)'),
        'network': Q(group__name='شبکه فروش پرسنل'), 'camp': Q(group__name='کمپ'),
        'me': Q(notes__icontains='[channel:greenlife_me]'),
        'telegram': _channel_q('telegram') | Q(referrer__user__username='telegram-lead-source'),
        'instagram': _channel_q('instagram') | Q(source_url__iregex=r'^https?://(www\.)?instagram\.com/'),
    }
    return Case(*(When(overrides.get(key) or _channel_q(key), then=Value(key))
                  for key in CHANNELS if key != 'other'),
                default=Value('other'), output_field=CharField())


def _visible(request):
    leads = scoped_queryset(request, ReferralLead.objects.filter(school_enrollment__isnull=True))
    profile = request.user.profile
    if profile.role == 'manager' and not request.user.is_superuser:
        return leads.filter(assigned_to__branch_id=profile.branch_id) if profile.branch_id else leads.none()
    return leads


def _queues(request, leads, now, *, operator=False):
    desk, page = request.GET.get('desk', 'auto'), request.GET.get('page', '1')
    backlog = operator and desk == 'backlog'
    if ((not backlog and desk not in (*PRIORITY, 'auto')) or not page.isascii() or not page.isdigit()
            or len(page) > 7 or not int(page)):
        return JsonResponse({'error': 'invalid queue'}, status=400)
    if 'recover' in request.GET:
        owner = request.GET['recover']
        if (operator or desk != 'first' or set(request.GET) - {'recover', 'page', 'desk'}
                or len(request.GET.getlist('recover')) != 1 or not owner.isascii()
                or not owner.isdigit() or len(owner) > 18 or not int(owner)):
            return JsonResponse({'error': 'invalid recovery'}, status=400)
        data = first_call_recovery(leads, now, int(owner), int(page))
    elif backlog:
        data = first_call_recovery(leads, now, request.user.profile.pk, int(page), operator=True)
        data['backlog'] = data['counts']['first']
        data['counts'] = {}
    else:
        data = worklists(leads, now, selected=desk, page=int(page), operator=operator)
        # Only fall back when the live queue is empty. Recheck it on every refresh.
        if operator and desk == 'auto' and request.GET.get('fallback') == '1' and not data['rows']:
            older = first_call_recovery(leads, now, request.user.profile.pk, int(page), operator=True)
            data.update(rows=older['rows'], page=older['page'], pages=older['pages'],
                        backlog=older['counts']['first'])
    data['stamp'] = now.strftime('%H:%M:%S')
    if not operator:
        pulse = AgentScanPulse.objects.filter(pk=1).values_list('checked_at', flat=True).first()
        data['scan'] = pulse.isoformat() if pulse else None
        data['healthy'] = bool(pulse and now - timedelta(minutes=11) <= pulse <= now)
        data['scope'] = getattr(request, 'country_scope_code', '') or 'ALL'
    return JsonResponse(data)


@never_cache
@require_GET
@login_required
def priorities(request):
    profile = getattr(request.user, 'profile', None)
    if not (request.user.is_active and profile and profile.is_active and profile.role == 'call_center'):
        raise PermissionDenied
    # Same ownership predicate as call_center_lead, including assigned international leads.
    leads = ReferralLead.objects.filter(assigned_to=profile)
    return _queues(request, leads, timezone.now().astimezone(TEHRAN), operator=True)


def _bucket(finance):
    values = dict(total=0, contacted=0, booked=0)
    if finance:
        values.update(paid=0, millions=Decimal(0))
    return values


def _observed(leads, start, now):
    # Attribute documented activity to the first desk even after a transfer.
    # A final plaque or an explicit attempt log is evidence of an attempt, not
    # an answered call. Editing a promise or a status does not qualify.
    window = dict(lead_id=OuterRef('pk'), created_at__gte=OuterRef('agent_opportunity__detected_at'),
                  created_at__lte=now)
    later = VisitAppointment.objects.filter(**window).exclude(status__in=('cancelled', 'no_show'))
    attempt = LeadFollowUpLog.objects.filter(action='attempt', **window)
    final = LeadCallSession.objects.filter(state='final', **window)
    return leads.filter(
        agent_opportunity__detected_at__range=(start, now), agent_opportunity__desk__in=PRIORITY,
    ).order_by().annotate(later_booking=Exists(later), later_attempt=Exists(attempt) | Exists(final))


def _results(leads, start, now, finance):
    # A separate cohort for subsequent outcomes. A lead detected today can be
    # months old. Count it once and never credit a payment made before detection.
    receipts = defaultdict(list)
    if finance:
        rows = receipt_leads('approved').filter(occurred_at__range=(start, now))
        for key, stamp, amount in rows.values_list('origin', 'occurred_at', 'amount').iterator():
            receipts[key].append((stamp, amount))

    def add(bucket, key, cutoff, booked, contact):
        bucket['total'] += 1
        bucket['booked'] += int(booked)
        bucket['contacted'] += int(contact)
        if finance:
            amounts = [amount for at, amount in receipts.get(str(key), ()) if at >= cutoff]
            bucket['paid'] += int(bool(amounts))
            bucket['millions'] += _millions(sum(amounts))

    incoming = _bucket(finance)
    channels = {}
    cohort = leads.filter(created_at__range=(start, now)).order_by().annotate(
        origin_channel=channel_case(), contact_seen=recorded_contact(), booking_seen=HAS_BOOKING,
    )
    for key, stamp, channel, booked, contact, url in cohort.values_list(
            'pk', 'created_at', 'origin_channel', 'booking_seen', 'contact_seen', 'source_url').iterator():
        label = CHANNELS[channel]
        if url.startswith(TAG) and CODE.fullmatch(url[len(TAG):]):
            channel, label = 'link-' + url[len(TAG):], 'کمپین ' + url[len(TAG):]
        if channel not in channels:
            channels[channel] = dict(key=channel, label=label, **_bucket(finance))
        add(channels[channel], key, stamp, booked, contact)
        add(incoming, key, stamp, booked, contact)
    desks = {key: dict(key=key, **_bucket(finance)) for key in ('first', 'due', 'retry', 'unassigned')}
    found = _observed(leads, start, now)
    detected = _bucket(finance)
    for key, stamp, desk, booked, contact in found.values_list(
            'pk', 'agent_opportunity__detected_at', 'agent_opportunity__desk',
            'later_booking', 'later_attempt').iterator():
        add(detected, key, stamp, booked, contact)
        add(desks[desk], key, stamp, booked, contact)
    ranking = sorted(channels.values(), key=lambda r: (-r.get('millions', 0), -r['booked'], -r['total'], r['key']))
    return dict(incoming=incoming, channels=ranking, detected=detected, desks=list(desks.values()), finance=finance)


@never_cache
@require_GET
@management_required
def office(request):
    now = timezone.now().astimezone(TEHRAN)
    leads = _visible(request)
    days = request.GET.get('days', '7')
    view = request.GET.get('view', '')
    acquired = request.GET.get('acquired')
    is_acquisition = view == 'acquisition' or acquired is not None
    if is_acquisition and ('channel' in request.GET or 'pending' in request.GET or
            (acquired is not None and (view or acquired not in AGENTS or len(request.GET.getlist('acquired')) != 1))):
        return JsonResponse({'error': 'invalid acquisition'}, status=400)
    channel = request.GET.get('channel', '')
    pending = request.GET.get('pending')
    if pending is not None and (
            pending not in PRIORITY or len(request.GET.getlist('pending')) != 1
            or 'channel' in request.GET or request.GET.get('view') == 'results'):
        return JsonResponse({'error': 'invalid pending desk'}, status=400)
    tagged = channel.startswith('link-') and CODE.fullmatch(channel[5:])
    valid_days = ('1', '7', '30', '90') if is_acquisition else ('1', '7')
    if days not in valid_days or (channel and channel not in CHANNELS and not tagged):
        return JsonResponse({'error': 'invalid cohort'}, status=400)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=int(days) - 1)
    if view in ('results', 'acquisition'):
        finance = (may_manage(request.user) and request.user.profile.role != 'manager'
                   and getattr(request, 'country_scope_code', '') in ('', 'IR', 'ALL'))
        report = acquisition if view == 'acquisition' else _results
        return JsonResponse(dict(days=int(days), **report(leads, start, now, finance)))
    if acquired:
        leads = leads.filter(created_at__gte=start, created_at__lt=now,
                             agent_intake__agent=acquired, agent_intake__fresh=True)
    if pending:
        # Limit by the original detection desk, then let worklists enforce
        # current eligibility (including consent) and prioritize the current desk.
        leads = _observed(leads, start, now).filter(
            agent_opportunity__desk=pending, later_attempt=False, later_booking=False)
    elif tagged:
        leads = leads.filter(created_at__range=(start, now), source_url=TAG + channel[5:])
    elif channel:
        leads = leads.filter(created_at__range=(start, now)).exclude(
            source_url__startswith=TAG, source_url__regex=r'utm_campaign=[a-z][a-z0-9-]{2,35}$'
        ).alias(origin_channel=channel_case()).filter(origin_channel=channel)
    return _queues(request, leads, now)
