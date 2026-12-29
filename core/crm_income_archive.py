"""Reporting cutover: CRM receipts remain historical evidence, not current income.

No records, review status, source payload or flower decisions are rewritten.
Before 1405/10/01 (Tehran midnight), the established reports are unchanged.
"""
from datetime import datetime
from zoneinfo import ZoneInfo
from django.conf import settings
from django.db.models import Q
from .jalali import jalali_to_gregorian


CRM_INCOME_CUTOVER = datetime(*jalali_to_gregorian(1405, 10, 1), tzinfo=ZoneInfo('Asia/Tehran'))


def enabled():
    return getattr(settings, 'CRM_INCOME_ARCHIVE_ENABLED', True)


def archived_income_q():
    if not enabled():
        return Q(pk__in=[])
    return Q(source='crm', entry_type='inc', occurred_at__gte=CRM_INCOME_CUTOVER)


def reportable_income_rows(queryset):
    """Exclude archived CRM receipts; retain all other source/type/date rows."""
    return queryset.exclude(archived_income_q())


def archived_income_rows(queryset):
    return queryset.filter(archived_income_q())


def is_archived_income(receipt):
    return (
        enabled() and receipt.source == 'crm' and receipt.entry_type == 'inc'
        and receipt.occurred_at >= CRM_INCOME_CUTOVER
    )
