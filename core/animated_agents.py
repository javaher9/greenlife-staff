from datetime import datetime, timedelta

from django.conf import settings
from django.db.models import Count, Q, Sum
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .instagram_inbound_setup import last_inbound_message
from .telegram_setup import public_setup_url
from .views import _is_executive_user
from .all_leads_views import management_required
from .call_center_identity import call_center_display_name
from .animated_channel_details import HANDLES, PROVIDER_RECEIPTS, SEARCH_REPORT, SITES, detail
from .lead_management_views import _lead_hub_queryset
from .follow_up_agenda import due_follow_up_scope
from .executive_finance_hub_views import local_boundary, million_toman
from .call_center_deposit_views import DEPOSIT_MARKER
from .jalali import gregorian_to_jalali, jalali_to_gregorian
from .models import (
    FinancialTransaction,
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



def executive_agent_cards(request, leads, now):
    """Read-only snapshots; timestamps describe reads, not autonomous AI jobs."""
    today = now.date()
    due = due_follow_up_scope(leads).aggregate(
        overdue=Count('pk', filter=Q(next_follow_up__lt=today)),
        today=Count('pk', filter=Q(next_follow_up=today)),
    )
    cards = [{
        'key': 'sales', 'title': 'ایجنت پیگیری فروش', 'status': 'خواندن زنده Staff',
        'checked': now.isoformat(), 'value': due['overdue'], 'unit': 'پیگیری عقب‌افتاده',
        'summary': f"{due['today']} پیگیری مقرر امروز",
        'next': 'ابتدا موعدهای گذشته را بررسی کنید',
        'schedule': 'به‌روزرسانی هنگام مشاهده صفحه؛ هر ۲۵ ثانیه',
        'url': reverse('management_follow_up_agenda') + '?tab=overdue',
        'link': 'فهرست پیگیری‌ها',
    }]
    # Match the existing executive-only finance view exactly; never expose
    # financial totals through the broader management room permission.
    if (request.user.username or '').lower() in settings.EXECUTIVE_USERNAMES:
        jy, jm, _ = gregorian_to_jalali(today.year, today.month, today.day)
        first = datetime(*jalali_to_gregorian(jy, jm, 1)).date()
        next_jy, next_jm = (jy + 1, 1) if jm == 12 else (jy, jm + 1)
        end = datetime(*jalali_to_gregorian(next_jy, next_jm, 1)).date()
        scope = FinancialTransaction.objects.filter(
            Q(branch__country__code='IR') | Q(
                branch__isnull=True, source='manual', entry_type='inc',
                raw_data__payment_kind=DEPOSIT_MARKER, raw_data__country_code='IR',
            ), entry_type='inc',
        )
        received = scope.filter(review_status='approved', occurred_at__gte=local_boundary(first),
                                occurred_at__lt=local_boundary(end)).aggregate(v=Sum('amount'))['v']
        pending = scope.filter(review_status='pending', source='manual',
                               raw_data__payment_kind=DEPOSIT_MARKER).aggregate(
                                   v=Sum('amount'), n=Count('pk'))
        cards.append({
            'key': 'finance', 'title': 'ایجنت درآمد و وصول', 'status': 'خواندن زنده اسناد تأییدشده',
            'checked': now.isoformat(), 'value': million_toman(received),
            'unit': 'دریافت ثبت‌شده ماه · میلیون تومان',
            'summary': f"{pending['n']} بیعانه در انتظار تأیید؛ {million_toman(pending['v'] or 0)} میلیون تومان",
            'next': 'بررسی بیعانه‌های تأییدنشده و عملکرد تارگت اول',
            'schedule': 'به‌روزرسانی هنگام مشاهده صفحه؛ هر ۲۵ ثانیه',
            'url': reverse('executive_finance_hub'), 'link': 'داشبورد مالی مدیرعامل',
            'secondary_url': reverse('sales_targets_dashboard'), 'secondary_link': 'تارگت فروش',
        })
    report = SEARCH_REPORT
    cards.append({
        'key': 'seo', 'title': 'ایجنت سئو و مقالات',
        'status': 'آخرین گزارش ذخیره‌شده؛ نه اتصال زنده',
        'checked': report['checked'], 'value': report['stats']['کلیک جست‌وجو'],
        'unit': 'کلیک گوگل · ' + report['period'],
        'summary': str(report['stats']['نمایش در جست‌وجو']) + ' نمایش در آخرین گزارش',
        'next': 'دریافت گزارش جدید Windsor و تعیین صفحات اولویت‌دار',
        'schedule': 'زمان‌بندی داخل Staff هنوز متصل نیست',
        'source': 'greenlifeclinics.com', 'link': 'جزئیات گزارش سئو',
    })
    return cards

@never_cache
@require_GET
@management_required
def room(request):
    now = timezone.localtime()
    leads = _lead_hub_queryset(request, ReferralLead.objects.all())
    states = room_connections(now)
    if 'source' in request.GET:
        name = request.GET['source']
        if name not in {*SITES, *HANDLES, 'ورودی مشترک وب', 'یوتیوب', 'تلگرام', 'بله', 'واتساپ', 'پیامک', 'لینکدین', 'شبکه فروش', 'GreenLife ME', 'مدارس', 'کمپ'}:
            return JsonResponse({'error': 'unknown source'}, status=404)
        data = detail(name, leads, now)
        data['status_label'] = states.get(name, 'تأیید نشده')
        if name == 'تلگرام' and (request.user.is_superuser or _is_executive_user(request.user)):
            data['setup_url'] = public_setup_url()
        return JsonResponse(data)
    agents = executive_agent_cards(request, leads, now)
    leads = leads.filter(status='new')
    counts = dict(leads.order_by().values('assigned_to_id').annotate(n=Count('pk')).values_list('assigned_to_id', 'n'))
    staff = EmployeeProfile.objects.filter(role='call_center', is_active=True, user__is_active=True)
    if request.user.profile.role == 'manager':
        staff = staff.filter(branch_id=request.user.profile.branch_id) if request.user.profile.branch_id else staff.none()
    present = set(Attendance.objects.filter(date=now.date(), user_id__in=staff.values('user_id'), check_in__lte=now, check_out__isnull=True, break_started_at__isnull=True).values_list('user_id', flat=True))
    flowers = [dict(name=call_center_display_name(f), online=f.user_id in present, assigned=counts.get(f.pk, 0),
                    held=None, url=reverse('management_all_leads') + '?state=open&flower=' + str(f.pk))
               for f in staff.select_related('user').order_by('pk')]
    groups = []
    def group(label, names):
        items = [{'name': name, 'on': name in states, 'status_label': states.get(name, 'تأیید نشده')}
                 for name in names]
        groups.append({'label': label, 'items': items})
    group('وب‌سایت‌ها', ['ورودی مشترک وب', *SITES])
    group('اینستاگرام', HANDLES)
    group('شبکه‌ها و پیام‌رسان‌ها', ['یوتیوب', 'تلگرام', 'بله', 'واتساپ', 'پیامک', 'لینکدین'])
    group('ورودی‌های دیگر', ['شبکه فروش', 'GreenLife ME', 'مدارس', 'کمپ'])
    data = dict(agents=agents,groups=groups,newCount=sum(counts.values()),unassigned=counts.get(None,0),flowers=flowers,
                live=True,stamp=now.strftime('%H:%M:%S'))
    if request.GET.get('format') == 'json':
        return JsonResponse(data)
    return render(request,'core/animated_agents.html',{'room_data':data})
