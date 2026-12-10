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


def _validated_stats(report):
    return {
        key: report[key] for key in METRICS
        if type(report.get(key)) is int and 0 <= report[key] <= 9007199254740991
    }


def _weekly_comparison(start, end, stats, previous, followers_as_of=None):
    if not isinstance(previous, dict) or end - start != timedelta(days=6):
        return None
    try:
        prior_start = date.fromisoformat(previous['period_start'])
        prior_end = date.fromisoformat(previous['period_end'])
    except (KeyError, TypeError, ValueError):
        return None
    if prior_start != start - timedelta(days=7) or prior_end != start - timedelta(days=1):
        return None
    prior_stats = _validated_stats(previous)
    deltas = {key: value - prior_stats[key] for key, value in stats.items() if key in prior_stats}
    # Don't mistake a current lifetime follower count for a past period-end snapshot.
    if (followers_as_of != end.isoformat()
            or previous.get('followers_as_of') != prior_end.isoformat()):
        deltas.pop('followers', None)
    rate_declined = False
    if {'profile_views', 'profile_links_taps'} <= deltas.keys():
        current_visits, prior_visits = stats['profile_views'], prior_stats['profile_views']
        if current_visits > 0 and prior_visits > 0:
            rate_declined = (stats['profile_links_taps'] * prior_visits
                             < prior_stats['profile_links_taps'] * current_visits)
    if not deltas:
        return None
    return {
        'period_start': prior_start.isoformat(),
        'period_end': prior_end.isoformat(),
        'deltas': {METRICS[key]: value for key, value in deltas.items()},
        'profile_link_rate_declined': rate_declined,
    }


def _growth_next_step(fresh, comparison):
    if not fresh:
        return 'اول گزارش تازه را بررسی کنید؛ دادهٔ قدیمی مبنای تصمیم نیست.'
    if not comparison:
        return 'گزارش هفتهٔ قبل را با همین بازه و معیارها تکمیل کنید.'
    deltas = comparison['deltas']
    followers = deltas.get(METRICS['followers'])
    views = deltas.get(METRICS['views'])
    profile = deltas.get(METRICS['profile_views'])
    if views is not None and views > 0 and followers is not None and followers <= 0:
        return 'بازدید بیشتر شده ولی فالوور رشد نکرده؛ ریلزهای پربازدید و بازدید پروفایل را در Insights مقایسه کنید.'
    if comparison.get('profile_link_rate_declined'):
        return 'به نسبت بازدید پروفایل، کلیک دکمه‌ها کمتر شده؛ لینک و متن دعوتِ پروفایل را بررسی کنید.'
    if profile is not None and profile < 0:
        return 'بازدید پروفایل افت کرده؛ ریلزهایی را که بیشترین بازدید داشته‌اند از نظر دعوت به دیدن پروفایل مرور کنید.'
    if followers is not None and followers < 0:
        return 'فالوور کم شده؛ در Insights جداگانه فالوهای جدید و آنفالوها را بررسی کنید.'
    if views is not None and views < 0:
        return 'بازدید افت کرده؛ بازدید 3 ریلز اخیر را در این دو هفته مقایسه کنید.'
    return 'در Insights بهترین محتوای هفته را پیدا کنید و یک نمونهٔ مشابه برای آزمون بعدی انتخاب کنید.'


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
        numeric = _validated_stats(report)
        if not numeric:
            continue
        stats = {METRICS[key]: value for key, value in numeric.items()}
        fresh = age <= MAX_AGE and end >= today - timedelta(days=2)
        comparison = _weekly_comparison(start, end, numeric, report.get('previous_period'),
                                        report.get('followers_as_of'))
        reports[handle] = {
            'checked_at': checked.isoformat(),
            'period_start': start.isoformat(),
            'period_end': end.isoformat(),
            'stats': stats,
            'fresh': fresh,
            'weekly_comparison': comparison,
            'next_step': _growth_next_step(fresh, comparison),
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
    return {
        'active': active,
        'running': active and fresh,
        'label': label,
        'data_label': data_label,
        'starts_on': GROWTH_START.isoformat(),
        'ends_on': None,
        'report': report,
    }
