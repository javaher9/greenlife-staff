"""Reconcile lead-cohort outcomes against the approved Staff income ledger."""
from collections import defaultdict
from decimal import Decimal

from django.db.models import Case, CharField, Value, When
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast, Coalesce

from .models import FinancialTransaction
from .sales_target_views import _deposit_filter, _millions


def revenue_by_lead(leads, now):
    """Finance-authorized caller supplies a visibility-scoped ReferralLead queryset.

    All figures are in millions of toman. Received is gross approved manual
    income, including deposits. Settled sales overlap receipts and are never
    added to them. Never use a CRM import, lead status, mirrored ReferralSale,
    matching phone or patient name as evidence of another payment.
    """
    created = dict(leads.order_by().values_list('pk', 'created_at'))
    result = {pk: dict(sold=0, salesMillions=Decimal(0), receivedMillions=Decimal(0),
                       depositMillions=Decimal(0)) for pk in created}
    if not created:
        return result

    # A standalone deposit can later be attached to a visit. Keep its explicit
    # lead ID as in receipt_leads(), counting each transaction through one path.
    keys = {str(pk): pk for pk in created}
    receipts = FinancialTransaction.objects.filter(
        source='manual', entry_type='inc', review_status='approved',
        occurred_at__gte=min(created.values()), occurred_at__lt=now,
    ).exclude(sale_reason='skin_care').order_by().annotate(
        origin=Coalesce(Cast(KeyTextTransform('lead_id', 'raw_data'), CharField()),
                        Cast('appointment__lead_id', CharField())),
        deposit=Case(When(_deposit_filter(), then=Value(True)), default=Value(False)),
    ).filter(origin__in=keys)

    # Only one-to-one and forward joins here. Group split payments per visit,
    # then count the invoice once and the paying lead once across all visits.
    totals = defaultdict(Decimal)
    deposits = defaultdict(Decimal)
    for (origin, stamp, amount, deposit, visit, owner, booked, status,
         plan_status, paid_at, price) in receipts.values_list(
             'origin', 'occurred_at', 'amount', 'deposit', 'appointment_id',
             'appointment__lead_id', 'appointment__created_at', 'appointment__status',
             'appointment__consultation_plan__status', 'appointment__consultation_plan__paid_at',
             'appointment__consultation_plan__final_amount_toman').iterator():
        pk = keys[origin]
        if stamp < created[pk] or (not deposit and owner != pk):
            continue
        result[pk]['receivedMillions'] += _millions(amount)
        if deposit:
            result[pk]['depositMillions'] += _millions(amount)
        if owner != pk or not created[pk] <= booked < now or status in ('cancelled', 'no_show'):
            continue
        invoice = (pk, visit, status, plan_status, paid_at, price)
        totals[invoice] += amount
        if deposit:
            deposits[invoice] += amount

    for invoice, received in totals.items():
        pk, _, status, plan_status, paid_at, price = invoice
        if plan_status is None and status == 'completed':
            # Legacy closed visits have no invoice. A deposit alone is never a sale.
            value = received - deposits[invoice]
        elif plan_status == 'paid' and paid_at and created[pk] <= paid_at < now:
            # Plans are in toman, ledger rows in rial. Recheck full coverage so
            # a subsequently cancelled payment cannot leave a stale paid sale.
            value = price * 10
        else:
            continue
        if 0 < value <= received:
            result[pk]['sold'] = 1
            result[pk]['salesMillions'] += _millions(value)
    return result
