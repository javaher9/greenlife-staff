"""Source details for the management room. Public provider receipts are dated."""
import re
from datetime import date
from urllib.parse import quote
from zoneinfo import ZoneInfo

from django.db.models import Count, Max, Q
from django.urls import reverse

from .animated_lead_journey import source_journey
from .instagram_views import INSTAGRAM_PAGE_SOURCES
from .lead_management_views import _channel_q


# Successful authenticated getMe / channels.list(mine=True) checks via Composio.
# These dated observations are distinct from Staff's current CRM aggregates.
PROVIDER_RECEIPTS = {
    'تلگرام': {
        'account': '@Greenlifeclinicsbot',
        'url': 'https://t.me/Greenlifeclinicsbot',
        'checked': '2026-12-01T21:59:00Z',
    },
    'یوتیوب': {
        'account': '@greenlifeclinic',
        'url': 'https://www.youtube.com/channel/UCJ3k_fXz6dW82EIvRxJUoSQ',
        'checked': '2026-12-01T21:59:00Z',
        'stats': {'مشترک': 175, 'ویدیو': 47, 'بازدید کانال': 26809},
    },
}
SEARCH_REPORT = {
    'provider': 'Google Search Console · Windsor.ai',
    'period': '2026-11-28',
    'checked': '2026-12-01T22:00:00Z',
    'stats': {'کلیک جست‌وجو': 46, 'نمایش در جست‌وجو': 325},
}
SITES = ('greenlifeclinics.com', 'drjavaherian.com', 'greenlife-international.com',
         'rejim.ir', 'greenliferealstates.com')
# Confirmed SEO plans, in Tehran local dates. These are separate from search
# statistics and website lead connectivity.
SEO_PLAN_DATES = {
    'greenlifeclinics.com': (date(2026, 12, 9), date(2027, 1, 7)),
}
# Display-only accounts: do not change the CRM's Instagram intake choices.
HANDLES = {
    **{'@' + value.lstrip('@'): key for key, value in INSTAGRAM_PAGE_SOURCES.items()},
    '@greenlifeclinics.tr': None,
    '@greenlifeclinics.slim': None,
    '@greenlife.bees': None,
}


def seo_plan_status(domain, now):
    period = SEO_PLAN_DATES.get(domain)
    if period is None:
        return {'active': False, 'label': 'برنامه سئو ثبت نشده'}
    start, end = period
    today = now.astimezone(ZoneInfo('Asia/Tehran')).date()
    active = start <= today <= end
    return {
        'active': active,
        'label': 'برنامه سئو فعال' if active else 'برنامه سئو غیرفعال',
        'ends_on': end.isoformat(),
    }


def detail(name, leads, now, *, since=None, before=None, finance=False):
    receipt = PROVIDER_RECEIPTS.get(name)
    result = {'name': name, 'url': None, 'crm': None, 'receipt': receipt}
    if name in ('یوتیوب', 'تلگرام'):
        result['consultation_url'] = reverse('youtube_consultation' if name == 'یوتیوب' else 'telegram_consultation')
    if receipt:
        result['url'] = receipt['url']
    if name == 'greenlifeclinics.com':
        result['search_report'] = SEARCH_REPORT
    if name in SITES:
        result['url'] = 'https://' + name
        result['seo'] = seo_plan_status(name, now)
        match = Q(source_url__iregex=r'^https?://(www\.)?' + re.escape(name) + r'([/?#:]|$)')
    elif name in HANDLES:
        result['url'] = 'https://www.instagram.com/' + quote(name[1:]) + '/'
        handle = name[1:].lower()
        slug = HANDLES[name] or handle.replace('.', '_')
        page_keys = '|'.join(map(re.escape, (slug, handle)))
        instagram_form = Q(source_url__icontains='/instagram/')
        tagged_form = instagram_form & Q(source_url__iregex=r'[?&]source=[^&#]+')
        profile_link = Q(source_url__iregex=r'^https?://(www\.)?instagram\.com/')
        page_notes = Q(notes__icontains=f'[instagram_page:{slug}]') | Q(notes__icontains=f'[instagram_page:{handle}]')
        # An explicitly tagged URL survives note edits and older forms that defaulted to the main page.
        organic = ((page_notes & ~tagged_form & ~profile_link)
                   | (tagged_form & Q(source_url__iregex=rf'[?&]source=({page_keys})([&#]|$)'))
                   | Q(source_url__iregex=r'^https?://(www\.)?instagram\.com/' + re.escape(handle) + r'([/?#]|$)'))
        paid = (Q(notes__icontains=f'[ad_page:{handle}]')
                | (instagram_form & Q(source_url__iregex=rf'[?&]ad_page=({page_keys})([&#]|$)')))
        match = paid | (organic & ~Q(notes__icontains='[ad_page:') & ~Q(source_url__iregex=r'[?&]ad_page=[^&#]+'))
    elif name in ('تلگرام', 'واتساپ', 'بله', 'ورودی مشترک وب'):
        key = {'تلگرام': 'telegram', 'واتساپ': 'whatsapp', 'بله': 'bale', 'ورودی مشترک وب': 'website'}[name]
        match = _channel_q(key)
    elif name in ('پیامک', 'یوتیوب', 'لینکدین'):
        key = {'پیامک': 'sms', 'یوتیوب': 'youtube', 'لینکدین': 'linkedin'}[name]
        match = Q(notes__icontains=f'[channel:{key}]') | Q(source_url__iregex=rf'[?&]utm_source={key}(&|#|$)')
    elif name in ('شبکه فروش', 'کمپ'):
        match = Q(group__name='شبکه فروش پرسنل' if name == 'شبکه فروش' else name)
    else:
        routes = {'مدارس': 'schools_dashboard', 'GreenLife ME': 'me_members'}
        if name in routes:
            result['url'] = reverse(routes[name])
        match = Q(school_enrollment__isnull=False) if name == 'مدارس' else Q(notes__icontains='[channel:greenlife_me]')
    if name in ('تلگرام', 'یوتیوب'):
        source = 'telegram' if name == 'تلگرام' else 'youtube'
        match |= Q(referrer__user__username=source + '-lead-source')
    attributed = leads.filter(match)
    result['journey'] = source_journey(attributed, since=since, before=before, finance=finance)
    # Display-only handles can have individually attributable leads without a CRM integration.
    if name in HANDLES and HANDLES[name] is None:
        return result
    result['crm'] = attributed.aggregate(
        today=Count('pk', filter=Q(created_at__gte=now.replace(hour=0, minute=0, second=0, microsecond=0))),
        new=Count('pk', filter=Q(status='new')),
        last=Max('created_at'),
    )
    return result
