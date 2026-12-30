"""Human display only; use canonical ISO filters for form values, URLs and APIs."""
from django import template
from core.staff_dates import UNSPECIFIED, calendar_country, format_staff_date
register=template.Library()

@register.simple_tag(takes_context=True)
def gl_date(context,value,country=UNSPECIFIED,with_time=False):
    code=calendar_country(context.get('request'),country)
    return format_staff_date(value,code,with_time=with_time)
