"""Dated SEO provider receipts, separated from Staff's live CRM state.

These are observations from connected ChatGPT/Composio tools, not OAuth
credentials or real-time provider heartbeats. Never represent them as a
Staff-side connection or automatically spend provider credits.
"""
from datetime import timedelta

from django.utils.dateparse import parse_datetime

from .animated_channel_details import SITES


CHECKED = '2026-12-01T18:46:01Z'
MAIN = 'greenlifeclinics.com'
PROVIDERS = (
    dict(name='Google Search Console', short='GSC', color='#69aefb',
         source='Windsor.ai / Google Search Console', state='verified', checked=CHECKED,
         summary='دریافت واقعی داده‌های سرچ کنسول انجام شد.',
         sites=[MAIN], url='https://search.google.com/search-console?resource_id=https%3A%2F%2Fgreenlifeclinics.com%2F'),
    dict(name='Ahrefs', short='Ah', color='#f5ad65', source='Composio Instant',
         state='registered', checked=CHECKED, sites=[],
         summary='حساب Instant فعال است؛ اتصال اختصاصی دامنه یا درخواست تحلیلی پولی تأیید نشده.',
         url='https://dashboard.composio.dev/'),
    dict(name='DataForSEO', short='DF', color='#8aafff', source='Composio Instant',
         state='registered', checked=CHECKED, sites=[],
         summary='حساب Instant فعال است؛ آزمون پولی یا اتصال اختصاصی دامنه انجام نشده.',
         url='https://dashboard.composio.dev/'),
    dict(name='OpenSEO', short='OS', color='#65dfac', source='Composio / OpenSEO',
         state='setup', checked=CHECKED, sites=[],
         summary='پاسخ حساب تأیید شد؛ هنوز هیچ پروژه یا سرچ کنسول به OpenSEO اختصاص داده نشده.',
         url='https://app.openseo.so/'),
    dict(name='WPVibe', short='WV', color='#c4a4ff', source='WPVibe',
         state='verified', checked='2026-12-01T04:51:00Z', sites=[MAIN],
         pending_sites=['drjavaherian.com'],
         summary='دسترسی خواندن گرین‌لایف تأیید شده؛ سایت دکتر ثبت است اما اتصال فعلی آن بررسی نشده. انتشار از این گزارش نتیجه‌گیری نمی‌شود.',
         url='https://mcp.wpvibe.ai/account'),
    dict(name='WPWriter', short='WW', color='#d5a6ef', source='WPWriter',
         state='registered', checked=CHECKED, sites=[MAIN],
         summary='سایت گرین‌لایف در فهرست اتصال REST با وضعیت فعال ثبت است؛ آزمون مستقیم انتشار انجام نشده.',
         url='https://www.wpwriter.com/'),
)


def seo_engine(now, website_enabled=False):
    providers = []
    for receipt in PROVIDERS:
        p = dict(receipt)
        if now >= parse_datetime(p['checked']) + timedelta(hours=24):
            p['state'] = 'stale'
        providers.append(p)
    sites = []
    for domain in SITES:
        confirmed = [p['name'] for p in providers if domain in p['sites'] and p['state'] != 'stale']
        pending = [p['name'] for p in providers
                   if domain in p.get('pending_sites', []) or (domain in p['sites'] and p['state'] == 'stale')]
        sites.append({'name': domain, 'providers': confirmed, 'pending': pending,
                      'url': 'https://' + domain})
    return {'providers': providers, 'sites': sites,
            'staffLeadEnabled': bool(website_enabled), 'directProviderRefresh': False}
