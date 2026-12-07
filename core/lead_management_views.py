from datetime import date, timedelta

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.contrib import messages
from django.views.decorators.http import require_POST

from .call_center_identity import (
    FlowerLeadProxy, FlowerProfileProxy, call_center_display_name,
)
from .models import AuditLog, EmployeeProfile, ReferralLead, ReferralSale, StaffNotification
from .instagram_views import INSTAGRAM_PAGE_SOURCES
from .jalali import gregorian_to_jalali, jalali_to_gregorian
from .country_workspace import scoped_queryset


ALLOWED_ROLES = ('admin', 'manager', 'internal_manager')
OPEN_STATUSES = ('new', 'contacted', 'appointment')

def _management_flower_candidates():
    """Include Gandom in manual management choices, not automatic lead rotation."""
    gandom=(Q(user__first_name__icontains='گندم') |
            Q(user__last_name__icontains='گندم') |
            Q(user__username__icontains='gandom') |
            Q(user__username__icontains='gandam') |
            Q(job_title__icontains='گندم'))
    return EmployeeProfile.objects.filter(is_active=True,user__is_active=True).filter(
        Q(role='call_center') | gandom
    )


def _management_flower_target(pk):
    return _management_flower_candidates().filter(pk=pk).select_related('user').first()




def _lead_hub_queryset(request, queryset):
    """Temporary shared Lead Hub: Iran + Türkiye together for management.

    Country remains structured on each lead. Use ?market=IR/TR to narrow.
    """
    profile=getattr(request.user,'profile',None)
    if profile and profile.role in ALLOWED_ROLES:
        return queryset
    return scoped_queryset(request,queryset)


def _apply_market_filter(queryset, market):
    market=(market or '').strip().upper()
    if market in ('IR','TR'):
        return queryset.filter(country__code=market)
    return queryset
STATUS_FILTER_CHOICES = (
    ('new', 'جدید'),
    ('contacted', 'تماس گرفته شد'),
    ('follow_up', 'نیاز به پیگیری مجدد'),
    ('appointment', 'نوبت داده شد'),
    ('visited', 'مراجعه کرد'),
    ('won', 'فروش موفق'),
    ('lost', 'تمایل به پیگیری ندارد'),
)


def _person_name(user):
    if not user:
        return '—'
    return user.get_full_name() or user.username or '—'


def _network_root(profile):
    if not profile:
        return None
    root = profile
    seen = set()
    while getattr(root, 'sponsor_id', None) and root.pk not in seen:
        seen.add(root.pk)
        root = root.sponsor
    return root


def _enrich_referral_group_label(lead):
    group = getattr(lead, 'group', None)
    if not group or group.name != 'شبکه فروش پرسنل':
        return
    referrer = getattr(lead, 'referrer', None)
    if not referrer:
        return
    root = _network_root(referrer)
    referrer_name = _person_name(getattr(referrer, 'user', None))
    root_name = _person_name(getattr(root, 'user', None)) if root else '—'
    label = f'معرف: {referrer_name} · شبکه: {root_name}'
    creator = getattr(lead, 'created_by', None)
    if creator and getattr(creator, 'id', None) != getattr(referrer, 'user_id', None):
        label += f' · ثبت: {_person_name(creator)}'
    group.name = label


def _attention_reason(lead, now, today):
    if not lead.assigned_to_id:
        return 'بدون مسئول؛ باید به یک اپراتور تخصیص داده شود'
    latest_assignment = lead.assigned_at or lead.created_at
    if lead.status == 'new' and latest_assignment < now - timedelta(hours=2):
        return 'بیش از ۲ ساعت از آخرین ارجاع گذشته و هنوز تماس ثبت نشده'
    if lead.status in OPEN_STATUSES and lead.next_follow_up and lead.next_follow_up < today:
        return 'موعد پیگیری گذشته و باید دوباره پیگیری شود'
    return 'نیاز به بررسی مدیر'


class AttentionLeadProxy(FlowerLeadProxy):
    """Structured urgent-queue row; presentation stays in the dashboard template."""

    def __init__(self, lead, now, today):
        super().__init__(lead)
        self._attention_now = now
        self._attention_today = today

    @property
    def full_name(self):
        return self._flower_lead.full_name

    @property
    def attention_reason(self):
        return _attention_reason(self._flower_lead, self._attention_now, self._attention_today)

    @property
    def call_url(self):
        phone=''.join(ch for ch in (self._flower_lead.phone or '') if ch.isdigit() or ch=='+')
        return f'tel:{phone}'

    @property
    def manage_url(self):
        return reverse('referral_lead_manage', args=[self._flower_lead.pk])

    @property
    def manage_label(self):
        return 'تخصیص مسئول' if not self._flower_lead.assigned_to_id else 'باز کردن پرونده'

    @property
    def attention_kind(self):
        lead=self._flower_lead
        if not lead.assigned_to_id:
            return 'unassigned'
        if lead.next_follow_up and lead.next_follow_up < self._attention_today:
            return 'overdue'
        if lead.status == 'new':
            return 'untouched'
        return 'review'

    @property
    def attention_short_reason(self):
        labels={
            'unassigned':'بدون مسئول',
            'overdue':'پیگیری عقب‌افتاده',
            'untouched':'تماس نشده',
            'review':'نیاز به بررسی',
        }
        return labels[self.attention_kind]

    @property
    def attention_age_label(self):
        lead=self._flower_lead
        point=lead.assigned_at or lead.created_at
        if not point:
            return '—'
        delta=max(timedelta(0),self._attention_now-point)
        minutes=int(delta.total_seconds()//60)
        if minutes < 60:
            return f'{max(1,minutes)} دقیقه'
        hours=minutes//60
        if hours < 24:
            return f'{hours} ساعت'
        return f'{hours//24} روز'


def _channel_q(channel):
    marker = f'[channel:{channel}]'
    advertising_q = (
        Q(notes__icontains='[entry:advertising]')
        | Q(source_url__icontains='/instagram/ads/')
        | Q(source_url__icontains='utm_medium=paid_story')
        | Q(source_url__icontains='utm_medium=paid_social')
    )
    if channel == 'advertising':
        return advertising_q
    instagram_q = (
        Q(group__name__in=('اینستاگرام', 'اینستاگرام جدید', 'اینستاگرام - لینک'))
        | Q(notes__icontains='[channel:instagram]')
        | Q(notes__icontains='[instagram_page:')
        | Q(source_url__icontains='/instagram/')
        | Q(source_url__icontains='utm_source=instagram')
    )
    if channel == 'instagram':
        return instagram_q & ~advertising_q
    if channel == 'telegram':
        return Q(group__name='تلگرام - لینک') | Q(notes__icontains='[channel:telegram]') | Q(notes__icontains='ورودی مستقیم فرم تلگرام') | Q(source_url__icontains='/telegram/')
    if channel == 'bale':
        return Q(group__name='بله - لینک') | Q(notes__icontains='[channel:bale]') | Q(notes__icontains='ورودی مستقیم فرم بله') | Q(source_url__icontains='/bale/')
    if channel == 'beytoote':
        return (
            Q(notes__icontains='[channel:beytoote]')
            | Q(source_url__icontains='/beytoote/')
            | Q(source_url__icontains='bitoteh')
            | Q(source_url__icontains='utm_source=beytoote')
            | Q(notes__icontains='"utm_source":"beytoote"')
        )
    if channel == 'aparat':
        return Q(notes__icontains='[channel:aparat]') | Q(source_url__icontains='/aparat/')
    if channel == 'website':
        website_q=Q(notes__icontains=marker) | Q(source_url__icontains='greenlifeclinics.com')
        return (
            website_q
            & ~instagram_q
            & ~Q(source_url__icontains='/telegram/')
            & ~Q(source_url__icontains='/bale/')
            & ~Q(source_url__icontains='/beytoote/')
            & ~Q(source_url__icontains='/aparat/')
            & ~Q(source_url__icontains='utm_source=beytoote')
            & ~Q(notes__icontains='"utm_source":"beytoote"')
        )
    if channel == 'crm':
        return Q(notes__icontains=marker) | Q(source_url__icontains='crm')
    if channel == 'whatsapp':
        return Q(notes__icontains=marker) | Q(source_url__icontains='whatsapp') | Q(source_url__icontains='wa.me')
    if channel == 'campaign':
        campaign_q=Q(notes__icontains=marker) | Q(source_url__icontains='utm_campaign=')
        return (
            campaign_q
            & ~Q(source_url__icontains='utm_source=beytoote')
            & ~Q(notes__icontains='"utm_source":"beytoote"')
        )
    return Q()


def _channel_counts(leads):
    channels = [('advertising','تبلیغات','#f97316'),('instagram','اینستاگرام','#ec4899'),('website','وب‌سایت','#3b82f6'),('beytoote','بیتوته','#f97316'),('aparat','آپارات','#06b6d4'),('crm','CRM','#8b5cf6'),('whatsapp','واتس‌اپ','#22c55e'),('campaign','کمپین / UTM','#f59e0b'),('telegram','تلگرام','#38bdf8'),('bale','بله','#10b981')]
    claimed = Q(pk__in=[])
    rows = []
    for key, label, color in channels:
        q = _channel_q(key); count = leads.filter(q).count(); rows.append({'key':key,'label':label,'count':count,'color':color}); claimed |= q
    rows.extend([{'key':'panel','label':'ثبت در پنل','count':leads.filter(source='panel').count(),'color':'#06b6d4'},{'key':'qr','label':'QR','count':leads.filter(source='qr').count(),'color':'#14b8a6'},{'key':'other','label':'سایر / قدیمی','count':leads.exclude(claimed).filter(source='link').count(),'color':'#94a3b8'}])
    max_count = max([row['count'] for row in rows] or [1]) or 1
    for row in rows: row['bar'] = round(row['count'] * 100 / max_count, 1)
    return rows


def _instagram_page_rows(leads):
    instagram = leads.filter(_channel_q('instagram'))
    rows = []
    claimed = Q(pk__in=[])
    for slug, label in INSTAGRAM_PAGE_SOURCES.items():
        q = Q(notes__icontains=f'[instagram_page:{slug}]')
        page_qs = instagram.filter(q)
        rows.append({
            'slug': slug,
            'label': label,
            'total': page_qs.count(),
            'link': page_qs.filter(source='link').count(),
            'manual': page_qs.filter(source='panel').count(),
        })
        claimed |= q
    legacy = instagram.exclude(claimed).count()
    if legacy:
        rows.append({
            'slug': 'legacy',
            'label': 'قدیمی / نامشخص',
            'total': legacy,
            'link': instagram.exclude(claimed).filter(source='link').count(),
            'manual': instagram.exclude(claimed).filter(source='panel').count(),
        })
    return rows


def _successful_lead_ids(leads):
    """A successful lead is either explicitly won or has a real approved/paid sale."""
    paid_ids = ReferralSale.objects.filter(
        lead__in=leads, status__in=('approved', 'paid')
    ).values_list('lead_id', flat=True)
    return leads.filter(Q(status='won') | Q(pk__in=paid_ids)).values_list('pk', flat=True).distinct()


def _operational_status_rows(leads, total):
    successful_ids = _successful_lead_ids(leads)
    successful_count = leads.filter(pk__in=successful_ids).count()
    rows = [
        ('new','جدید',leads.filter(status='new').count()),
        ('contacted','تماس گرفته شد',leads.filter(status__in=('contacted','appointment','visited','won','lost')).count()),
        ('appointment','نوبت داده شد',leads.filter(status__in=('appointment','visited','won')).count()),
        ('follow_up','نیاز به پیگیری مجدد',leads.filter(status='contacted',next_follow_up__isnull=False).count()),
        ('lost','تمایل به پیگیری ندارد',leads.filter(status='lost').count()),
        ('visited','مراجعه کرد',leads.filter(status__in=('visited','won')).count()),
        ('won','فروش موفق',successful_count),
    ]
    return [{'key':key,'label':label,'count':count,'percent':round(count*100/total,1) if total else 0} for key,label,count in rows]



def _filtered_leads_for_trend(request):
    """Apply only source/operator dimensions to the live 30-day trend."""
    leads=_lead_hub_queryset(request,ReferralLead.objects.all())
    market_filter=(request.GET.get('market') or '').strip().upper()
    leads=_apply_market_filter(leads,market_filter)
    source_filter=(request.GET.get('source') or '').strip()
    operator_filter=(request.GET.get('operator') or '').strip()
    if source_filter in ('advertising','instagram','website','beytoote','aparat','crm','whatsapp','campaign','telegram','bale'):
        leads=leads.filter(_channel_q(source_filter))
    elif source_filter in ('panel','qr','link'):
        leads=leads.filter(source=source_filter)
    if operator_filter.isdigit():
        leads=leads.filter(assigned_to_id=int(operator_filter))
    return leads


@login_required
def lead_management_trend_data(request):
    """Live 30-day Lead Hub series, refreshed by the dashboard every 10 seconds."""
    profile=getattr(request.user,'profile',None)
    if not profile or profile.role not in ALLOWED_ROLES:
        return JsonResponse({'detail':'forbidden'},status=403)

    today=timezone.localdate()
    start=today-timedelta(days=29)
    leads=_filtered_leads_for_trend(request).filter(created_at__date__gte=start,created_at__date__lte=today)

    rows={
        row['day']:row
        for row in leads.annotate(day=TruncDate('created_at')).values('day').annotate(
            leads=Count('id',distinct=True),
            contacted=Count(
                'id',
                filter=Q(status__in=('contacted','appointment','visited','won','lost'))|~Q(contact_result=''),
                distinct=True,
            ),
            appointments=Count(
                'id',
                filter=Q(status__in=('appointment','visited','won'))|Q(appointments__isnull=False),
                distinct=True,
            ),
            won=Count(
                'id',
                filter=Q(status='won')|Q(sale__status__in=('approved','paid')),
                distinct=True,
            ),
        )
    }

    series=[]
    for offset in range(29,-1,-1):
        day=today-timedelta(days=offset)
        row=rows.get(day,{})
        jy,jm,jd=gregorian_to_jalali(day.year,day.month,day.day)
        series.append({
            'date':day.isoformat(),
            'label':f'{jm:02d}/{jd:02d}',
            'leads':int(row.get('leads') or 0),
            'contacted':int(row.get('contacted') or 0),
            'appointments':int(row.get('appointments') or 0),
            'won':int(row.get('won') or 0),
        })
    return JsonResponse({
        'series':series,
        'generated_at':timezone.localtime().strftime('%H:%M:%S'),
        'refresh_seconds':10,
    })


def _lead_attention_json_requested(request):
    return request.headers.get('x-requested-with') == 'XMLHttpRequest'


@require_POST
@login_required
def lead_attention_bulk_action(request):
    profile = getattr(request.user, 'profile', None)
    if not profile or profile.role not in ALLOWED_ROLES:
        if _lead_attention_json_requested(request):
            return JsonResponse({'ok':False,'error':'forbidden'},status=403)
        return render(request, 'core/lead_management_forbidden.html', status=403)

    # One-click "ارجاع" on an urgent row always means: send the lead back to
    # the owner already shown on that row. The manager should never have to
    # select the same flower/operator again from a second dropdown.
    same_owner_id = (
        request.POST.get('same_owner_lead_id')
        or (request.POST.get('lead_id') if request.POST.get('same_owner') == '1' else '')
        or ''
    ).strip()
    if same_owner_id.isdigit():
        lead = (
            _lead_hub_queryset(
                request,
                ReferralLead.objects.select_related('assigned_to__user'),
            )
            .filter(pk=int(same_owner_id))
            .exclude(status__in=('won','lost'))
            .first()
        )
        if not lead:
            message='لید فعال پیدا نشد.'
            if _lead_attention_json_requested(request):
                return JsonResponse({'ok':False,'error':'lead_not_found','message':message},status=404)
            messages.error(request,message)
            return redirect('lead_management_dashboard')

        operator=lead.assigned_to
        if not operator or operator.role!='call_center' or not operator.is_active or not operator.user.is_active:
            message='این لید مسئول فعال کال‌سنتر ندارد؛ ابتدا مسئول را تعیین کنید.'
            if _lead_attention_json_requested(request):
                return JsonResponse({'ok':False,'error':'operator_required','message':message},status=400)
            messages.warning(request,message)
            return redirect('lead_management_dashboard')

        from .referral_views import _default_call_center_group, _notify_call_center_assignment
        lead.group=_default_call_center_group(operator)
        lead.assigned_at=timezone.now()
        lead.save(update_fields=['group','assigned_at','updated_at'])

        # Re-referral to the same operator is an intentional management action,
        # so notify again even though assigned_to itself did not change.
        _notify_call_center_assignment(lead)
        operator_name=call_center_display_name(operator)
        message=f'لید به {operator_name} ارجاع شد.'
        if _lead_attention_json_requested(request):
            return JsonResponse({
                'ok':True,
                'lead_id':lead.pk,
                'operator_id':operator.pk,
                'operator':operator_name,
                'message':message,
            })
        messages.success(request,message)
        return redirect('lead_management_dashboard')

    # Backward-compatible bulk assignment path for older cached pages.
    ids = [int(x) for x in request.POST.getlist('lead_ids') if str(x).isdigit()]
    if not ids:
        messages.warning(request, 'حداقل یک لید را انتخاب کنید.')
        return redirect('lead_management_dashboard')
    operator_id = (request.POST.get('operator_id') or '').strip()
    if not operator_id.isdigit():
        messages.warning(request, 'مسئول پیگیری را انتخاب کنید.')
        return redirect('lead_management_dashboard')
    operator = _management_flower_target(int(operator_id))
    if not operator:
        messages.error(request, 'اپراتور انتخاب‌شده فعال نیست.')
        return redirect('lead_management_dashboard')
    leads = _lead_hub_queryset(request,ReferralLead.objects.all()).filter(pk__in=ids).exclude(status__in=('won','lost'))
    changed = 0
    from .referral_views import _default_call_center_group, _notify_call_center_assignment
    for lead in leads:
        was = lead.assigned_to_id
        lead.assigned_to = operator
        lead.group = _default_call_center_group(operator)
        lead.assigned_at = timezone.now()
        lead.save(update_fields=['assigned_to','group','assigned_at','updated_at'])
        if was != operator.id:
            _notify_call_center_assignment(lead)
        changed += 1
    messages.success(request, f'{changed} لید به {call_center_display_name(operator)} ارجاع شد.')
    return redirect('lead_management_dashboard')


@require_POST
@login_required
def lead_reassign_operator(request, pk):
    """Direct manager reassignment for a lead row."""
    is_ajax=request.headers.get('x-requested-with')=='XMLHttpRequest'

    def respond_error(message,status=400):
        if is_ajax:
            return JsonResponse({'ok':False,'message':message},status=status)
        messages.error(request,message)
        return redirect('lead_management_dashboard')

    profile=getattr(request.user,'profile',None)
    if not profile or profile.role not in ALLOWED_ROLES:
        return respond_error('دسترسی مجاز نیست.',403)

    operator_id=(request.POST.get('operator_id') or '').strip()
    if not operator_id.isdigit():
        return respond_error('گل جدید را انتخاب کنید.')

    operator=_management_flower_target(int(operator_id))
    if not operator:
        return respond_error('گل انتخاب‌شده فعال نیست.',404)

    lead=_lead_hub_queryset(
        request,
        ReferralLead.objects.select_related('assigned_to__user'),
    ).filter(pk=pk).first()
    if not lead:
        return respond_error('لید پیدا نشد.',404)

    old_operator=lead.assigned_to
    old_name=call_center_display_name(old_operator) if old_operator else 'بدون مسئول'
    if old_operator and old_operator.pk==operator.pk:
        payload={
            'ok':True,'lead_id':lead.pk,'operator_id':operator.pk,
            'operator':call_center_display_name(operator),'unchanged':True,
            'message':'این لید از قبل برای همین گل است.',
        }
        return JsonResponse(payload) if is_ajax else redirect('lead_management_dashboard')

    # Critical operation: one direct SQL UPDATE only.
    try:
        changed=ReferralLead.objects.filter(pk=pk).update(
            assigned_to_id=operator.pk,
            assigned_at=timezone.now(),
        )
    except Exception as exc:
        return respond_error(
            f'تغییر گل در دیتابیس انجام نشد ({exc.__class__.__name__}).',
            500,
        )

    if not changed:
        return respond_error('رکورد لید برای تغییر پیدا نشد.',404)

    # Non-critical side effects. None of these can undo reassignment.
    try:
        from .referral_views import _default_call_center_group
        group=_default_call_center_group(operator)
        ReferralLead.objects.filter(pk=pk).update(group_id=group.pk)
    except Exception:
        pass

    try:
        from .referral_views import _notify_call_center_assignment
        refreshed=ReferralLead.objects.select_related('assigned_to__user').get(pk=pk)
        _notify_call_center_assignment(refreshed)
    except Exception:
        pass

    try:
        AuditLog.objects.create(
            actor=request.user,action='lead_reassign',path=request.path,method='POST',
            object_type='ReferralLead',object_id=str(pk),
            summary=f'Lead reassigned: {old_name} -> {call_center_display_name(operator)}',
            metadata={'from_operator':getattr(old_operator,'pk',None),'to_operator':operator.pk},
        )
    except Exception:
        pass

    message=f'لید از {old_name} به {call_center_display_name(operator)} منتقل شد.'
    if is_ajax:
        return JsonResponse({
            'ok':True,'lead_id':pk,'operator_id':operator.pk,
            'operator':call_center_display_name(operator),
            'previous_operator':old_name,'message':message,
        })
    messages.success(request,message)
    return redirect('lead_management_dashboard')

@login_required
def lead_management_dashboard(request):
    profile = getattr(request.user, 'profile', None)
    if not profile or profile.role not in ALLOWED_ROLES:
        return render(request, 'core/lead_management_forbidden.html', status=403)

    now = timezone.now(); today = timezone.localdate(); start_week = today - timedelta(days=today.weekday()); start_month = today.replace(day=1)
    leads = ReferralLead.objects.select_related('country','assigned_to__user','group','referrer__user','referrer__sponsor__user','referrer__sponsor__sponsor__user','created_by').prefetch_related('appointments')
    leads = _lead_hub_queryset(request,leads)
    market_filter=(request.GET.get('market') or '').strip().upper()
    leads=_apply_market_filter(leads,market_filter)
    source_filter=(request.GET.get('source') or '').strip(); status_filter=(request.GET.get('status') or '').strip(); operator_filter=(request.GET.get('operator') or '').strip()
    search_query=(request.GET.get('q') or '').strip()
    filtered=leads
    if source_filter in ('advertising','instagram','website','crm','whatsapp','campaign','telegram','bale'): filtered=filtered.filter(_channel_q(source_filter))
    elif source_filter in ('panel','qr','link'): filtered=filtered.filter(source=source_filter)
    if status_filter=='follow_up': filtered=filtered.filter(status='contacted',next_follow_up__isnull=False)
    elif status_filter: filtered=filtered.filter(status=status_filter)
    if operator_filter.isdigit(): filtered=filtered.filter(assigned_to_id=int(operator_filter))
    if search_query:
        digits=''.join(ch for ch in search_query if ch.isdigit())
        search_q=Q(full_name__icontains=search_query)
        if digits:
            search_q |= Q(phone__icontains=digits)
            if digits.startswith('98') and len(digits)>10: search_q |= Q(phone__icontains='0'+digits[2:])
            elif digits.startswith('0'): search_q |= Q(phone__icontains=digits[1:])
        filtered=filtered.filter(search_q)

    total=leads.count(); today_count=leads.filter(created_at__date=today).count(); week_count=leads.filter(created_at__date__gte=start_week).count(); month_count=leads.filter(created_at__date__gte=start_month).count()
    contacted_count=leads.filter(status__in=('contacted','appointment','visited','won','lost')).count(); appointment_count=leads.filter(status__in=('appointment','visited','won')).count()
    successful_ids=_successful_lead_ids(leads); won_count=leads.filter(pk__in=successful_ids).count()
    conversion=round((won_count*100/total),1) if total else 0; contact_rate=round((contacted_count*100/total),1) if total else 0
    urgent_cutoff=now-timedelta(hours=2)
    stale_new_q=Q(status='new') & (
        Q(assigned_at__lt=urgent_cutoff) |
        Q(assigned_at__isnull=True,created_at__lt=urgent_cutoff)
    )
    overdue_attention_q=Q(status__in=OPEN_STATUSES,next_follow_up__lt=today) & (
        Q(assigned_to__isnull=True) |
        Q(assigned_at__lt=urgent_cutoff) |
        Q(assigned_at__isnull=True)
    )
    unassigned_count=leads.filter(assigned_to__isnull=True,status__in=OPEN_STATUSES).count(); overdue_count=leads.filter(overdue_attention_q).count(); untouched_count=leads.filter(stale_new_q).count()
    duplicate_phones=leads.exclude(phone='').values('phone').annotate(c=Count('id')).filter(c__gt=1).count()
    status_rows=_operational_status_rows(leads,total); source_rows=_channel_counts(leads); instagram_page_rows=_instagram_page_rows(leads)

    # Payroll review: count persisted lead records by their actual creator.
    # This report never changes payroll or call-center assignment.
    jy,jm,_=gregorian_to_jalali(today.year,today.month,today.day)
    raw_period=(request.GET.get('registrar_month') or '').strip().translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789'))
    try:
        selected_year,selected_month=map(int,raw_period.split('/'))
        if not (1300 <= selected_year <= jy and 1 <= selected_month <= 12 and (selected_year,selected_month)<=(jy,jm)):
            raise ValueError()
    except (ValueError,TypeError):
        selected_year,selected_month=jy,jm
    start_g=date(*jalali_to_gregorian(selected_year,selected_month,1))
    next_year,next_month=(selected_year+1,1) if selected_month==12 else (selected_year,selected_month+1)
    end_g=date(*jalali_to_gregorian(next_year,next_month,1))
    registrar_rows=[]
    registrar_stats=(leads.values('created_by_id','created_by__first_name','created_by__last_name','created_by__username')
        .annotate(total=Count('id'),today=Count('id',filter=Q(created_at__date=today)),
                  month=Count('id',filter=Q(created_at__date__gte=start_g,created_at__date__lt=end_g)))
        .order_by('-month','-today','-total'))
    for item in registrar_stats:
        first=(item['created_by__first_name'] or '').strip()
        last=(item['created_by__last_name'] or '').strip()
        username=item['created_by__username'] or ''
        name=' '.join(filter(None,(first,last))) or username or 'نامشخص / ثبت خودکار'
        registrar_rows.append({'id':item['created_by_id'],'name':name,'total':item['total'],
                               'today':item['today'],'month':item['month']})
    # The featured staff are fixed by business request, not automatically ranked.
    featured_names=('فاطمه راد','شیما عباسی','نادری','admin')
    def registrar_priority(row):
        name=row['name'].replace('ي','ی').replace('ك','ک')
        if 'راد' in name: return 0
        if 'عباسی' in name or 'لاله' in name: return 1
        if 'نادری' in name: return 2
        if name.lower()=='admin' or 'ادمین' in name: return 3
        return 4
    registrar_featured=sorted((row for row in registrar_rows if registrar_priority(row)<4),key=registrar_priority)[:4]
    registrar_month_options=[]
    opt_y,opt_m=jy,jm
    for _ in range(24):
        registrar_month_options.append({'value':f'{opt_y:04d}/{opt_m:02d}','label':f'{opt_y:04d}/{opt_m:02d}'})
        opt_y,opt_m=(opt_y-1,12) if opt_m==1 else (opt_y,opt_m-1)
    try:
        registrar_rate=max(0,min(int((request.GET.get('registrar_rate') or '8000').translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹','0123456789'))),10000000))
    except ValueError:
        registrar_rate=8000
    for row in registrar_rows:
        row['estimated_bonus']=row['month']*registrar_rate

    operator_rows=[]
    operators=_management_flower_candidates().select_related('user')
    for op in operators:
        qs=leads.filter(assigned_to=op); op_total=qs.count(); op_success_ids=_successful_lead_ids(qs); op_won=qs.filter(pk__in=op_success_ids).count(); op_contacted=qs.filter(status__in=('contacted','appointment','visited','won','lost')).count()
        operator_rows.append({'id':op.id,'name':call_center_display_name(op),'total':op_total,'new':qs.filter(status='new').count(),'contacted':op_contacted,'open':qs.filter(status__in=OPEN_STATUSES).count(),'overdue':qs.filter(status__in=OPEN_STATUSES,next_follow_up__lt=today).count(),'appointments':qs.filter(status__in=('appointment','visited','won')).count(),'won':op_won,'contact_rate':round(op_contacted*100/op_total,1) if op_total else 0,'conversion':round(op_won*100/op_total,1) if op_total else 0})
    operator_rows.sort(key=lambda x:(x['won'],x['appointments'],x['total']),reverse=True)
    group_rows=list(leads.exclude(group__isnull=True).values('group__name').annotate(count=Count('id')).order_by('-count')[:12])

    sales=ReferralSale.objects.filter(status__in=('approved','paid'),lead__in=leads); sales_amount=sales.aggregate(v=Sum('amount'))['v'] or 0
    instagram_sales_amount=sales.filter(lead__in=leads.filter(_channel_q('instagram'))).aggregate(v=Sum('amount'))['v'] or 0; website_sales_amount=sales.filter(lead__in=leads.filter(_channel_q('website'))).aggregate(v=Sum('amount'))['v'] or 0
    recent=list(filtered.order_by('-created_at')[:150])
    urgent_q=Q(assigned_to__isnull=True,status__in=OPEN_STATUSES)|stale_new_q|overdue_attention_q
    backlog_cutoff=now-timedelta(days=7)
    recent_followup_cutoff=today-timedelta(days=2)
    active_attention_q=urgent_q & (
        Q(created_at__gte=backlog_cutoff) |
        Q(assigned_at__gte=backlog_cutoff) |
        Q(next_follow_up__gte=recent_followup_cutoff)
    )
    backlog_attention_q=urgent_q & ~(
        Q(created_at__gte=backlog_cutoff) |
        Q(assigned_at__gte=backlog_cutoff) |
        Q(next_follow_up__gte=recent_followup_cutoff)
    )
    attention_current=list(
        leads.filter(active_attention_q).distinct()
        .order_by('-assigned_at','-created_at')[:10]
    )
    attention_backlog_qs=leads.filter(backlog_attention_q).distinct()
    attention_backlog_count=attention_backlog_qs.count()
    attention_backlog=list(attention_backlog_qs.order_by('-created_at')[:15])
    for lead in recent: _enrich_referral_group_label(lead)
    integration_rows=[{'name':'Instagram Form','state':'connected','detail':'فرم فعلی مستقیماً وارد ReferralLead می‌شود.'},{'name':'Website','state':'ready','detail':'برای اتصال فرم سایت به ورودی یکپارچه آماده است.'},{'name':'CRM','state':'ready','detail':'وب‌هوک/API ورودی برای اتصال CRM طراحی شده است.'},{'name':'WhatsApp / Campaigns','state':'ready','detail':'قابل اتصال با source و UTM مستقل.'}]
    return render(request,'core/lead_management_dashboard.html',{'lead_kpis':{'total':total,'today':today_count,'week':week_count,'month':month_count,'contacted':contacted_count,'appointments':appointment_count,'won':won_count,'conversion':conversion,'contact_rate':contact_rate,'unassigned':unassigned_count,'overdue':overdue_count,'untouched':untouched_count,'duplicates':duplicate_phones,'sales_amount':sales_amount,'instagram_sales_amount':instagram_sales_amount,'website_sales_amount':website_sales_amount},'status_rows':status_rows,'source_rows':source_rows,'instagram_page_rows':instagram_page_rows,'group_rows':group_rows,'operator_rows':operator_rows,'registrar_rows':registrar_rows,'registrar_featured':registrar_featured,'registrar_month_options':registrar_month_options,'registrar_selected_month':f'{selected_year:04d}/{selected_month:02d}','registrar_rate':registrar_rate,'recent_leads':[FlowerLeadProxy(lead) for lead in recent],'attention_current':[AttentionLeadProxy(lead, now, today) for lead in attention_current],'attention_backlog':[AttentionLeadProxy(lead, now, today) for lead in attention_backlog],'attention_backlog_count':attention_backlog_count,'attention_total_count':len(attention_current)+attention_backlog_count,'integration_rows':integration_rows,'operators':[FlowerProfileProxy(op) for op in operators],'source_filter':source_filter,'status_filter':status_filter,'operator_filter':operator_filter,'market_filter':market_filter,'search_query':search_query,'status_choices':STATUS_FILTER_CHOICES,'market_counts':{'all':ReferralLead.objects.count(),'IR':ReferralLead.objects.filter(country__code='IR').count(),'TR':ReferralLead.objects.filter(country__code='TR').count()}})
