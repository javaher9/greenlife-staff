"""Human display only; use canonical ISO filters for form values, URLs and APIs."""
from django import template
from core.staff_dates import UNSPECIFIED, calendar_country, format_staff_date
register=template.Library()

@register.simple_tag(takes_context=True)
def gl_date(context,value,country=UNSPECIFIED,with_time=False,fallback_country=UNSPECIFIED):
    # Resolve each candidate as a separate optional tag argument. Django's
    # |default:nullable.relation.country evaluates the argument eagerly and
    # raises VariableDoesNotExist when the relation is absent.
    code=calendar_country(context.get('request'),country)
    if code is None and fallback_country is not UNSPECIFIED:
        code=calendar_country(context.get('request'),fallback_country)
    return format_staff_date(value,code,with_time=with_time)
