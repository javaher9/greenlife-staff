from datetime import datetime, timedelta

from django.db.models import Count, Max, Q
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .instagram_inbound_setup import last_inbound_message
from .instagram_room_health import health_snapshot, instagram_badge
from .instagram_growth_room import growth_snapshot, growth_status
from .telegram_setup import public_setup_url
from .views import _is_executive_user
from .all_leads_views import management_required
from .animated_agent_operations import TEHRAN, clinic_snapshot
from .animated_lead_journey import flower_waits
from .me_members_views import may_manage
from .animated_centres import centre_snapshot
from .franchise_views import room_summary as franchise_summary
from .animated_presence import pump_presence
from .lead_routing import _live_assignment_allowed, eligible_operator_user_ids
from .call_center_identity import call_center_display_name
from .animated_channel_details import HANDLES, PROVIDER_RECEIPTS, SEARCH_REPORT, SITES, detail, seo_plan_status
from .lead_management_views import _lead_hub_queryset
from .models import (
    ApiServerSettings, Attendance, EmployeeProfile, InstagramIntegrationSettings, ReferralLead,
    SmsMessageLog, TelegramConsultationContext, WebsiteLeadIntegrationSettings, WhatsAppNumber,
)


def room_connections(now):
    # A dated receipt proves a capability at that time. Old receipts stay in details.
    recent = now - timedelta(days=7)
    states = {}
    for name, receipt in PROVIDER_RECEIPTS.items():
        if datetime.fromisoformat(receipt['checked']) >= recent:
            states[name] = 'حساب تأییدشده'
    if TelegramConsultationContext.objects.filter(updated_at__gte=recent).exists():
        states['تلگرام'] = 'دریافت پیام'
    if WhatsAppNumber.objects.filter(is_active=True, connection_status='connected', last_webhook_at__gte=recent).exists():
        states['واتساپ'] = 'رویداد دریافتی'
    if (ApiServerSettings.objects.filter(pk=1, is_enabled=True).exclude(api_key_cipher='').exists()
            and SmsMessageLog.objects.filter(status='accepted', created_at__gte=recent).exclude(provider_ids=[]).exists()):
        states['پیامک'] = 'ارسال پذیرفته‌شده'
    if datetime.fromisoformat(SEARCH_REPORT['checked']) >= recent:
        states['greenlifeclinics.com'] = 'آمار جست‌وجو'
    website = WebsiteLeadIntegrationSettings.objects.filter(pk=1, is_enabled=True).exclude(api_key_cipher='').exists()
    ig = InstagramIntegrationSettings.objects.filter(pk=1, is_enabled=True).first()
    if ig and ig.is_configured and ig.instagram_user_id:
        inbound = last_inbound_message(ig.instagram_user_id)
        token_valid = ig.connected_at and ig.is_connected and (not ig.token_expires_at or ig.token_expires_at > now)
        for handle in HANDLES:
            if handle.lstrip('@').casefold() == ig.username.lstrip('@').casefold():
                if inbound and inbound >= recent:
                    states[handle] = 'دایرکت دریافتی'
                elif token_valid:
                    states[handle] = 'حساب پیکربندی‌شده'
    if website:
        states['ورودی مشترک وب'] = 'ورودی پیکربندی‌شده'
    return states


@never_cache
@require_GET
@management_required
def room(request):
    if request.GET.get('seo_home') == '1':
        from .agent_seo import probe
        return JsonResponse(probe())
    now = timezone.localtime()
    leads = _lead_hub_queryset(request, ReferralLead.objects.all())
    states = room_connections(now)
    ig_health = health_snapshot(now)
    can_view_growth = (request.user.is_superuser or request.user.profile.role == 'admin'
                       or _is_executive_user(request.user))
    growth_reports = growth_snapshot(now) if can_view_growth else {}
    if 'source' in request.GET:
        name = request.GET['source']
        if name not in {*SITES, *HANDLES, 'ورودی مشترک وب', 'یوتیوب', 'تلگرام', 'بله', 'واتساپ', 'پیامک', 'لینکدین', 'شبکه فروش', 'GreenLife ME', 'مدارس', 'کمپ'}:
            return JsonResponse({'error': 'unknown source'}, status=404)
        period = request.GET.get('period', 'today')
        cursor = request.GET.get('before', '')
        if period not in ('today', 'all', 'waiting') or (period == 'waiting' and name not in HANDLES) or (cursor and not (cursor.isascii() and cursor.isdigit() and len(cursor) <= 18)):
            return JsonResponse({'error': 'invalid filter'}, status=400)
        since = now.astimezone(TEHRAN).replace(hour=0, minute=0, second=0, microsecond=0) if period == 'today' else None
        finance = may_manage(request.user) and getattr(request, 'country_scope_code', '') in ('', 'IR', 'ALL')
        if request.user.profile.role == 'manager' and not request.user.is_superuser:
            branch_id = request.user.profile.branch_id
            leads = leads.filter(assigned_to__branch_id=branch_id) if branch_id else leads.none()
        if period == 'waiting':
            from .animated_lead_journey import awaiting_first_call
            refused = ReferralLead.objects.filter(call_profile__data__followup_consent='no').order_by()
            leads = leads.filter(awaiting_first_call()).exclude(pk__in=refused.values('pk'))
        data = detail(name, leads, now, since=since, before=int(cursor) if cursor else None, finance=finance)
        data['status_label'] = states.get(name, 'تأیید نشده')
        if name in HANDLES:
            data.update(instagram_badge(name, ig_health, states.get(name)))
            if period == 'waiting':
                data['crm'] = None
            if can_view_growth:
                growth = growth_status(name, now, growth_reports)
                if growth is not None:
                    data['growth'] = growth
        if name == 'تلگرام' and (request.user.is_superuser or _is_executive_user(request.user)):
            data['setup_url'] = public_setup_url()
        return JsonResponse(data)
    all_visible_leads = leads
    leads = leads.filter(status='new')
    queue = list(leads.order_by().values('assigned_to_id').annotate(size=Count('pk'), latest=Max('assigned_at')))
    counts = {row['assigned_to_id']: row['size'] for row in queue}
    assignments = {row['assigned_to_id']: row['latest'].isoformat() for row in queue if row['latest']}
    staff = EmployeeProfile.objects.filter(role='call_center', is_active=True, user__is_active=True)
    if request.user.profile.role == 'manager':
        staff = staff.filter(branch_id=request.user.profile.branch_id) if request.user.profile.branch_id else staff.none()
    present = set(Attendance.objects.filter(date=now.date(), user_id__in=staff.values('user_id'), check_in__lte=now, check_out__isnull=True, break_started_at__isnull=True).values_list('user_id', flat=True))
    # The return line reflects the older, overdue slice of the compressed Lead Hub.
    # Keep the original owner; do not create, redistribute or promote any lead.
    today = timezone.localdate(now)
    overdue = all_visible_leads.filter(
        status__in=("new", "contacted"), next_follow_up__lt=today,
    ).exclude(
        Q(created_at__gte=now - timedelta(days=7)) |
        Q(assigned_at__gte=now - timedelta(days=7)) |
        Q(next_follow_up__gte=today - timedelta(days=2))
    )
    return_counts = dict(overdue.filter(assigned_to_id__in=staff.values("pk"))
                         .order_by().values("assigned_to_id").annotate(n=Count("pk"))
                         .values_list("assigned_to_id", "n"))
    # Only the admin sees the ownerless slice of the shared cross-market Lead Hub.
    return_unassigned = (overdue.filter(assigned_to__isnull=True).count()
                         if request.user.is_superuser or request.user.profile.role == "admin" else None)
    eligible = eligible_operator_user_ids(today, now=now) if _live_assignment_allowed(now) else set()
    waits = flower_waits(all_visible_leads, staff, now)
    flowers = [dict(firstWait=waits.get(f.pk, {"count": 0, "oldestMinutes": None}),
                    name=call_center_display_name(f), online=f.user_id in present, assigned=counts.get(f.pk, 0),
                    returnCount=return_counts.get(f.pk, 0), held=f.user_id not in eligible, lastAssignment=assignments.get(f.pk), url=reverse('management_all_leads') + '?flower=' + str(f.pk))
               for f in staff.select_related('user').order_by('pk')]
    groups = []
    def group(label, names):
        items = [{'name': name, 'on': name in states, 'status_label': states.get(name, 'تأیید نشده')}
                 for name in names]
        for item in items:
            name = item['name']
            if name in SITES:
                item['seo'] = seo_plan_status(name, now)
            elif name in HANDLES:
                item.update(instagram_badge(name, ig_health, states.get(name)))
                item['status_label'] = item['health_label']
                item['on'] = item['health'] == 'healthy'
                if can_view_growth:
                    growth = growth_status(name, now, growth_reports)
                    if growth is not None:
                        item['growth'] = {k: v for k, v in growth.items() if k != 'report'}
        groups.append({'label': label, 'items': items})
    group('وب‌سایت‌ها', ['ورودی مشترک وب', *SITES])
    group('اینستاگرام', HANDLES)
    group('شبکه‌ها و پیام‌رسان‌ها', ['یوتیوب', 'تلگرام', 'بله', 'واتساپ', 'پیامک', 'لینکدین'])
    group('ورودی‌های دیگر', ['شبکه فروش', 'GreenLife ME', 'مدارس', 'کمپ'])
    data = dict(groups=groups,newCount=sum(counts.values()),unassigned=counts.get(None,0),flowers=flowers,
                live=True,stamp=now.strftime('%H:%M:%S'),
                clinic=clinic_snapshot(request, now), centres=centre_snapshot(request, now),
                pumpPresent=pump_presence(request, now),
                returnLine=dict(total=sum(return_counts.values()), unassigned=return_unassigned,
                                waiting=sum(f["returnCount"] for f in flowers if not f["online"])))
    if _is_executive_user(request.user):
        data['franchise'] = franchise_summary(now)
    if request.GET.get('format') == 'json':
        return JsonResponse(data)
    return render(request,'core/animated_agents.html',{'room_data':data})
