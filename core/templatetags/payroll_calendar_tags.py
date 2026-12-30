from django import template
from core.payroll_calendar import display_date
register = template.Library()
register.filter('payroll_date', display_date)
