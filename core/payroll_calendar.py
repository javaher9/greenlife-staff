"""Payroll-specific adapter around the shared Staff presentation calendar.

Payroll's existing period and stored date values remain canonical. Only human
labels/inputs change; previously canonical bound filter URLs render locally.
"""
import re
from datetime import date
from core.staff_dates import (
    StaffDateField, StaffDateInput, format_staff_date, normalize_calendar_country,
)


def calendar_code(request, profile=None):
    code = getattr(request, 'country_scope_code', '') or getattr(getattr(request, 'country_scope', None), 'code', '')
    if code in ('IR', 'TR'):
        return code
    # The existing Iranian payroll workspace also has legacy branchless profiles.
    return (getattr(getattr(profile, 'country', None), 'code', '')
            or getattr(getattr(getattr(profile, 'branch', None), 'country', None), 'code', '') or 'IR')


def display_date(value, code='IR'):
    rendered = format_staff_date(value, code)
    # Preserve the already existing native Gregorian date style in Turkey.
    return rendered.replace('/', '-') if normalize_calendar_country(code) == 'TR' else rendered


class PayrollJalaliInput(StaffDateInput):
    def __init__(self):
        super().__init__('IR', attrs={'autocomplete':'off'})
    def format_value(self, value):
        # The mission filter redirects with validated canonical Gregorian ISO
        # dates. The browser field still displays their equivalent Jalali day.
        if isinstance(value, str) and re.fullmatch(r'(?:1[7-9]|[2-9][0-9])[0-9]{2}-[0-9]{2}-[0-9]{2}', value):
            try:
                value = date.fromisoformat(value)
            except ValueError:
                pass
        return super().format_value(value)


class PayrollJalaliField(StaffDateField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault('widget', PayrollJalaliInput())
        super().__init__(*args, country='IR', allow_iso=True, **kwargs)


def configure_date(form, name, label, code='IR'):
    old = form.fields[name]
    if code == 'TR':
        return
    form.fields[name] = PayrollJalaliField(label=label, required=old.required, initial=old.initial, help_text=old.help_text)
