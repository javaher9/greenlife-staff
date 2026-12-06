"""Source details for the management room. Public provider receipts are dated."""
import re
from urllib.parse import quote

from django.db.models import Count, Max, Q
from django.urls import reverse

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
# Display-only accounts: do not change the CRM's Instagram intake choices.
HANDLES = {
    **{'@' + value.lstrip('@'): key for key, value in INSTAGRAM_PAGE_SOURCES.items()},
    '@greenlifeclinics.tr': None,
    '@greenlifeclinics.slim': None,
}


def detail(name, leads, now):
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
        match = Q(source_url__iregex=r'^https?://(www\.)?' + re.escape(name) + r'([/?#:]|$)')
    elif name in HANDLES:
        result['url'] = 'https://www.instagram.com/' + quote(name[1:]) + '/'
        if HANDLES[name] is None:
            return result
        match = Q(notes__icontains=f'[instagram_page:{HANDLES[name]}]')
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
        return result
    if name in ('تلگرام', 'یوتیوب'):
        source = 'telegram' if name == 'تلگرام' else 'youtube'
        match |= Q(referrer__user__username=source + '-lead-source')
    result['crm'] = leads.filter(match).aggregate(
        today=Count('pk', filter=Q(created_at__gte=now.replace(hour=0, minute=0, second=0, microsecond=0))),
        new=Count('pk', filter=Q(status='new')),
        last=Max('created_at'),
    )
    return result
