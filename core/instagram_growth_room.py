"""Read a private, server-local Instagram growth report for the executive room.

The daily analysis schedule is distinct from data freshness. Never store account
metrics, tokens or customer data in the repository. Missing data is not zero.
"""
import json
import os
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

GROWTH_HANDLES = frozenset((
    '@greenlifeclinics',
    '@greenlifeclinics.slim',
    '@greenlife.rejim.ir',
    '@greenlife.cafe',
    '@greenlife.bees',
    '@greenlife.camp',
    '@greenlifeclinics.tr',
    '@drjavaherian',
    '@greenlife.before.after',
))
GROWTH_START = date(2026, 12, 10)
MAX_AGE = timedelta(hours=36)
MAX_BYTES = 32768
METRICS = {
    'followers': 'فالوور',
    'views': 'بازدید',
    'reach': 'حساب‌های مشاهده‌کننده',
    'interactions': 'تعامل',
    'profile_views': 'بازدید پروفایل',
    'profile_links_taps': 'کلیک دکمه‌های پروفایل',
}


def growth_snapshot(now):
    path = os.environ.get('GREENLIFE_IG_GROWTH_FILE')
    if not path:
        return {}
    try:
        with open(path, encoding='utf-8') as source:
            raw = source.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return {}
        payload = json.loads(raw)
    except (OSError, UnicodeError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    reports = {}
    today = now.astimezone(ZoneInfo('Asia/Tehran')).date()
    for handle in GROWTH_HANDLES:
        report = payload.get(handle)
        if not isinstance(report, dict):
            continue
        try:
            checked = datetime.fromisoformat(report['checked_at'])
            age = now - checked
            start = date.fromisoformat(report['period_start'])
            end = date.fromisoformat(report['period_end'])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if age < -timedelta(minutes=2) or start > end or end >= today:
            continue
        stats = {
            label: report[key] for key, label in METRICS.items()
            if type(report.get(key)) is int and 0 <= report[key] <= 9007199254740991
        }
        if not stats:
            continue
        reports[handle] = {
            'checked_at': checked.isoformat(),
            'period_start': start.isoformat(),
            'period_end': end.isoformat(),
            'stats': stats,
            'fresh': age <= MAX_AGE and end >= today - timedelta(days=2),
        }
    return reports


def growth_status(handle, now, reports):
    handle = handle.casefold()
    if handle not in GROWTH_HANDLES:
        return None
    today = now.astimezone(ZoneInfo('Asia/Tehran')).date()
    active = today >= GROWTH_START
    label = 'پایش رشد برنامه‌ریزی شده' if not active else 'پایش روزانه رشد فعال'
    report = reports.get(handle)
    fresh = bool(report and report['fresh'])
    data_label = ('گزارش دریافتی و به‌روز' if fresh else
                  'گزارش قدیمی' if report else 'گزارش هنوز به Staff منتقل نشده')
    if active and not fresh:
        label = 'پایش رشد در انتظار دادهٔ تازه'
    return {
        'active': active,
        'running': active and fresh,
        'label': label,
        'data_label': data_label,
        'starts_on': GROWTH_START.isoformat(),
        'ends_on': None,
        'report': report,
    }
