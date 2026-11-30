from django import template

from intake.models import intake_status

register = template.Library()
register.filter('intake_status', intake_status)
