"""Read-only date scopes for the executive finance report.

All submitted dates are Jalali calendar days. SQL bounds are local midnight,
inclusive start and exclusive end; display values keep the inclusive end day.
"""
import re
from datetime import date, datetime, time, timedelta

from django.utils import timezone

from core.jalali import LATIN_DIGITS, gregorian_to_jalali, jalali_to_gregorian


PERIODS = {'today', 'yesterday', 'week', 'month', 'month_to_date',
           'previous_month', 'year', 'custom'}
COMPARISONS = {'none', 'previous_period', 'previous_month', 'same_month_days', 'custom'}
MAX_REPORT_DAYS = 3660


def jalali_label(day):
    jy, jm, jd = gregorian_to_jalali(day.year, day.month, day.day)
    return f'{jy:04d}/{jm:02d}/{jd:02d}'


def strict_jalali_date(value):
    raw = str(value or '').strip().translate(LATIN_DIGITS).replace('-', '/').replace('.', '/')
    if not re.fullmatch(r'[0-9]{4}/[0-9]{1,2}/[0-9]{1,2}', raw):
        raise ValueError('تاریخ را به شکل ۱۴۰۵/۰۹/۱۲ وارد کنید.')
    jy, jm, jd = map(int, raw.split('/'))
    if not (1300 <= jy <= 1600 and 1 <= jm <= 12 and 1 <= jd <= 31):
        raise ValueError('سال، ماه یا روز شمسی معتبر نیست.')
    converted = date(*jalali_to_gregorian(jy, jm, jd))
    # The legacy converter accepts overflow days. Round-tripping rejects them,
    # including Esfand 30 in a non-leap year.
    if gregorian_to_jalali(converted.year, converted.month, converted.day) != (jy, jm, jd):
        raise ValueError('این روز در ماه شمسی انتخاب‌شده وجود ندارد.')
    return converted



def period_navigation(value, period):
    """Adjacent full Jalali periods; clamp the day, never roll into another month.

    Legacy/custom modes remain available, with no ambiguous arrow semantics.
    Invalid anchors and the supported year boundary disable the relevant arrow.
    """
    result = {'previous': '', 'next': ''}
    if period not in {'today', 'month', 'year'}:
        return result
    try:
        day = strict_jalali_date(value)
    except (ValueError, OverflowError):
        return result
    jy, jm, jd = gregorian_to_jalali(day.year, day.month, day.day)
    for key, step in (('previous', -1), ('next', 1)):
        if period == 'today':
            candidate = day + timedelta(days=step)
        else:
            if period == 'month':
                target_year, month_index = divmod(jy * 12 + jm - 1 + step, 12)
                target_month = month_index + 1
            else:
                target_year, target_month = jy + step, jm
            if not 1300 <= target_year <= 1600:
                continue
            month_start = date(*jalali_to_gregorian(target_year, target_month, 1))
            _, month_end = month_edges(month_start)
            candidate = month_start + timedelta(days=min(jd, (month_end - month_start).days) - 1)
        candidate_value = jalali_label(candidate)
        try:
            strict_jalali_date(candidate_value)
        except (ValueError, OverflowError):
            continue
        result[key] = candidate_value
    return result


def aware_start(day):
    return timezone.make_aware(datetime.combine(day, time.min))


def month_edges(day):
    jy, jm, _ = gregorian_to_jalali(day.year, day.month, day.day)
    ny, nm = (jy + 1, 1) if jm == 12 else (jy, jm + 1)
    return date(*jalali_to_gregorian(jy, jm, 1)), date(*jalali_to_gregorian(ny, nm, 1))


def previous_month_edges(day):
    start, _ = month_edges(day)
    return month_edges(start - timedelta(days=1))


def period_days(day, period):
    if period == 'yesterday':
        return day - timedelta(days=1), day, 'روز قبل از تاریخ انتخابی'
    if period == 'week':
        return day - timedelta(days=6), day + timedelta(days=1), 'هفت روز تا تاریخ انتخابی'
    if period == 'previous_month':
        start, end = previous_month_edges(day)
        return start, end, 'ماه قبل'
    if period in {'month', 'month_to_date'}:
        start, end = month_edges(day)
        if period == 'month_to_date':
            return start, day + timedelta(days=1), 'از ابتدای ماه تا تاریخ انتخابی'
        return start, end, 'ماه کامل انتخابی'
    if period == 'year':
        jy, _, _ = gregorian_to_jalali(day.year, day.month, day.day)
        return (date(*jalali_to_gregorian(jy, 1, 1)),
                date(*jalali_to_gregorian(jy + 1, 1, 1)), 'سال کامل انتخابی')
    return day, day + timedelta(days=1), 'روز انتخابی'


def _custom_days(params, start_key, end_key):
    start = strict_jalali_date(params.get(start_key))
    inclusive_end = strict_jalali_date(params.get(end_key))
    if inclusive_end < start:
        raise ValueError('تاریخ پایان باید برابر یا پس از تاریخ شروع باشد.')
    if (inclusive_end - start).days + 1 > MAX_REPORT_DAYS:
        raise ValueError('طول بازه گزارش حداکثر ده سال است.')
    return start, inclusive_end + timedelta(days=1)


def _display_scope(start, end, label):
    return {
        'start': aware_start(start), 'end': aware_start(end), 'label': label,
        'start_day': start, 'end_day': end,
        'start_date': jalali_label(start), 'end_date': jalali_label(end - timedelta(days=1)),
        'day_count': (end - start).days,
        'range_label': f'{jalali_label(start)} تا {jalali_label(end - timedelta(days=1))}',
    }


def resolve_reporting_scope(params, default_day=None):
    params = params or {}
    day = default_day or timezone.localdate()
    errors = []
    if params.get('date'):
        try:
            day = strict_jalali_date(params.get('date'))
        except (ValueError, OverflowError) as exc:
            errors.append('تاریخ مبنا: ' + str(exc))
    period = params.get('period') or 'today'
    if period not in PERIODS:
        errors.append('بازه زمانی انتخاب‌شده معتبر نیست.')
        period = 'today'
    start, end, label = period_days(day, period)
    if period == 'custom':
        try:
            start, end = _custom_days(params, 'start_date', 'end_date')
            label = 'بازه دلخواه'
        except (ValueError, OverflowError) as exc:
            errors.append('بازه اصلی: ' + str(exc))
    result = _display_scope(start, end, label)
    result.update(day=day, period=period, valid=not errors, errors=errors,
                  date_value=str(params.get('date') or jalali_label(day)))

    mode = params.get('compare') or 'none'
    comparison = {'enabled': mode != 'none', 'valid': True, 'mode': mode,
                  'errors': [], 'start_date': '', 'end_date': '', 'day_count': 0,
                  'label': '', 'range_label': '', 'clamped': False, 'note': ''}
    if mode not in COMPARISONS:
        comparison.update(valid=False, errors=['روش مقایسه معتبر نیست.'])
    elif mode != 'none':
        try:
            if not result['valid']:
                raise ValueError('ابتدا تاریخ بازه اصلی را اصلاح کنید.')
            if mode == 'previous_period':
                comp_start, comp_end = start - (end - start), start
                comp_label = 'بازه قبل با تعداد روز برابر'
            elif mode == 'previous_month':
                comp_start, comp_end = previous_month_edges(start)
                comp_label = 'ماه کامل قبل از شروع بازه اصلی'
            elif mode == 'same_month_days':
                jy, jm, jd = gregorian_to_jalali(start.year, start.month, start.day)
                last = end - timedelta(days=1)
                ey, em, ed = gregorian_to_jalali(last.year, last.month, last.day)
                if (jy, jm) != (ey, em):
                    raise ValueError('روزهای مشابه ماه قبل برای بازه‌ای داخل یک ماه قابل محاسبه است.')
                prev_start, prev_end = previous_month_edges(start)
                last_dom = (prev_end - prev_start).days
                comp_start = prev_start + timedelta(days=min(jd, last_dom) - 1)
                comp_end = prev_start + timedelta(days=min(ed, last_dom))
                comp_label = 'روزهای مشابه ماه قبل'
                if jd > last_dom or ed > last_dom:
                    comparison['clamped'] = True
                    comparison['note'] = 'ماه قبل کوتاه‌تر است؛ روزهای ناموجود به آخرین روز آن ماه محدود شده‌اند.'
            else:
                comp_start, comp_end = _custom_days(params, 'compare_start', 'compare_end')
                comp_label = 'بازه مقایسه دلخواه'
            comparison.update(_display_scope(comp_start, comp_end, comp_label))
            comparison['has_future_days'] = comp_end - timedelta(days=1) > timezone.localdate()
        except (ValueError, OverflowError) as exc:
            comparison.update(valid=False, errors=['مقایسه: ' + str(exc)])
    result['comparison'] = comparison
    result['report_errors'] = errors + comparison['errors']
    return result
