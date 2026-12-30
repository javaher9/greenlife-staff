"""Opt-in human-visible Staff calendars. Machine timestamps/ISO protocols are unchanged."""
from datetime import date, datetime
from zoneinfo import ZoneInfo
from django import forms
from .jalali import LATIN_DIGITS, format_jalali, gregorian_to_jalali, parse_jalali

# Explicit calendar ownership, independent of UI language or user's physical location.
COUNTRY_CODES={'ir':'IR','iran':'IR','ایران':'IR','tr':'TR','turkey':'TR','türkiye':'TR','ترکیه':'TR'}
COUNTRY_ZONES={'IR':ZoneInfo('Asia/Tehran'),'TR':ZoneInfo('Europe/Istanbul')}
UNSPECIFIED=object()


def normalize_calendar_country(country):
    code=getattr(country,'code',country)
    return COUNTRY_CODES.get(str(code or '').strip().casefold())


def calendar_country(request=None,country=UNSPECIFIED):
    """Explicit row ownership overrides the workspace; mixed/unknown scopes cannot guess.

    Pass country='IR' for an explicitly Iranian operation. A missing explicit row
    value is intentionally not replaced by the request scope (it may be mixed).
    """
    if country is not UNSPECIFIED:return normalize_calendar_country(country)
    if request is None:return None
    code=getattr(request,'country_scope_code','')
    if code:return normalize_calendar_country(code)
    return normalize_calendar_country(getattr(request,'country_scope',None))


def format_staff_date(value,country,with_time=False):
    """Format trusted date/datetime only. Date-only values never shift across zones.

    Aware timestamps localize before date extraction; naive timestamps remain
    wall-clock values only if caller already knows they are local. Unknown
    calendar/date never silently emits a potentially wrong Gregorian or Jalali day.
    """
    if value is None or value=='':return '—'
    code=normalize_calendar_country(country)
    if not code:return 'تقویم نامشخص'
    if not isinstance(value,date):return '—'
    if isinstance(value,datetime):
        if value.utcoffset() is not None:value=value.astimezone(COUNTRY_ZONES[code])
    if code=='IR':return format_jalali(value,with_time=with_time,persian_digits=False)
    return value.strftime('%Y/%m/%d %H:%M' if with_time and isinstance(value,datetime) else '%Y/%m/%d')


def parse_staff_date(value,country,*,allow_iso=False):
    """Strict opt-in UI date parser. Return Gregorian date, never alter old parser.

    Iran normally accepts Jalali input. ISO is accepted only with explicit
    opt-in for existing canonical submissions. Turkey accepts Gregorian dates.
    Reject invalid dates and ambiguity instead of normalizing a rollover.
    """
    code=normalize_calendar_country(country)
    if not code:raise ValueError('تقویم کشور باید مشخص باشد.')
    if isinstance(value,datetime):return value.date()
    if isinstance(value,date):return value
    raw=str(value or '').strip().translate(LATIN_DIGITS)
    import re
    m=re.fullmatch(r'(\d{4})([/.-])(\d{1,2})\2(\d{1,2})',raw,flags=re.ASCII)
    if not m:raise ValueError('تاریخ را با سال، ماه و روز وارد کنید.')
    year,month,day=map(int,(m.group(1),m.group(3),m.group(4)))
    if code=='TR':return date(year,month,day)
    if allow_iso and m.group(2)=='-' and year>=1700:
        return date(year,month,day)
    if not (1300<=year<=1600 and 1<=month<=12 and 1<=day<=31):
        raise ValueError('تاریخ شمسی معتبر نیست.')
    result=parse_jalali(raw)
    if gregorian_to_jalali(result.year,result.month,result.day)!=(year,month,day):
        raise ValueError('تاریخ شمسی معتبر نیست.')
    return result


class StaffDateInput(forms.TextInput):
    """Visible text input; server conversion retains the canonical date type."""
    def __init__(self,country,attrs=None):
        self.country=normalize_calendar_country(country)
        super().__init__(attrs={'dir':'ltr','inputmode':'numeric',
            'placeholder':'1405/10/01' if self.country=='IR' else '2026/12/22',**(attrs or {})})
    def format_value(self,value):
        if value in (None,''):return ''
        # Invalid bound text must be retained for correction, not reinterpreted.
        if isinstance(value,str):return value
        return format_staff_date(value,self.country)


class StaffDateField(forms.DateField):
    """Use on explicitly localized UI forms only, not machine/API protocol forms."""
    def __init__(self,*args,country,allow_iso=False,**kwargs):
        self.country=normalize_calendar_country(country)
        if not self.country:raise ValueError('Country is required for a localized date field.')
        self.allow_iso=allow_iso
        kwargs.setdefault('widget',StaffDateInput(self.country))
        super().__init__(*args,**kwargs)
    def to_python(self,value):
        if value in self.empty_values:return None
        try:return parse_staff_date(value,self.country,allow_iso=self.allow_iso)
        except (TypeError,ValueError,OverflowError) as exc:raise forms.ValidationError(str(exc)) from exc
