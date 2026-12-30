"""Read-only localized date filters. Never silently widen a malformed filter."""
from dataclasses import dataclass
from datetime import date
from .staff_dates import calendar_country, normalize_calendar_country, format_staff_date, parse_staff_date

@dataclass(frozen=True)
class FilterDate:
    value: date|None
    text: str
    error: str = ''
    @property
    def iso(self):
        return self.value.isoformat() if self.value else ''

def filter_country(request):
    # Scope is authoritative in a single-country workspace. Mixed scope must
    # explicitly choose a calendar; selection never changes query access scope.
    return calendar_country(request) or normalize_calendar_country(request.GET.get('filter_calendar'))

def date_filter(request,key,country):
    query=request.GET
    local_key=key+'_local'
    localized=local_key in query
    raw=query.get(local_key if localized else key,'').strip()
    if not raw:return FilterDate(None,'')
    try:
        value=parse_staff_date(raw,country) if localized else date.fromisoformat(raw)
    except (ValueError,TypeError,OverflowError):
        return FilterDate(None,raw if localized else '', 'تاریخ فیلتر معتبر نیست؛ تقویم و تاریخ را بررسی کنید.')
    return FilterDate(value,format_staff_date(value,country) if country else '')

def range_filter(request,country):
    start,end=date_filter(request,'from',country),date_filter(request,'to',country)
    error=start.error or end.error
    if not error and start.value and end.value and start.value>end.value:
        error='تاریخ پایان باید پس از تاریخ شروع باشد.'
    return start,end,error

def range_context(request):
    country=filter_country(request)
    start,end,error=range_filter(request,country)
    return {'filter_country':country or '', 'filter_country_fixed':bool(calendar_country(request)),
        'from_date':start.iso,'to_date':end.iso,'from_date_local':start.text,'to_date_local':end.text,
        'date_filter_error':error}
