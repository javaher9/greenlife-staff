"""One-off accounting review for approved CRM receipts in Dey 1405.
The source is evidence, not proof of a first appointment or KPI credit.
No receipt or CRM data is changed; approval is receipt-level and audited.
"""
from datetime import datetime, date
from decimal import Decimal, InvalidOperation
from django.utils import timezone
from django.contrib.auth.models import User
from .models import FinancialTransaction, FlowerAttributionDecision
from .call_center_identity import active_finance_flower_users, finance_flower_display_name
from .jalali import jalali_to_gregorian

MONTH_START = date(*jalali_to_gregorian(1405, 10, 1))
MONTH_END = date(*jalali_to_gregorian(1405, 11, 1))
def boundaries():
    return (timezone.make_aware(datetime.combine(MONTH_START, datetime.min.time())),
            timezone.make_aware(datetime.combine(MONTH_END, datetime.min.time())))

def norm(s):
    return ' '.join(str(s or '').replace('ي','ی').replace('ك','ک').replace('\u200c',' ').split())

def source_flower(row):
    return norm(row.raw_data.get('گل'))[:120] if isinstance(row.raw_data,dict) else ''

def source_consistent(row):
    if not isinstance(row.raw_data,dict): return False
    try:
        raw = row.raw_data
        day = datetime.strptime(str(raw.get('تاریخ فیش پرداختی') or ''),'%m/%d/%Y').date()
        amount = Decimal(str(raw.get('مبلغ فیش پرداختی') or '').replace(',',''))
        return day == timezone.localtime(row.occurred_at).date() and amount == row.amount and amount > 0
    except (ValueError,TypeError,InvalidOperation):
        return False

def crm_scope(row):
    start,end=boundaries()
    return bool(row.source=='crm' and row.entry_type=='inc' and row.review_status=='approved' and
        row.amount>0 and row.external_id and row.branch_id and row.branch.country_id and
        row.branch.country.code=='IR' and start<=row.occurred_at<end and
        row.sale_reason!='skin_care')

def source_users(row, active=None, historical=None, labels=None):
    """Only exact, unambiguous aliases; genuine inactive historical match allowed
    only for the original CRM source label."""
    label=source_flower(row)
    active=list(active if active is not None else active_finance_flower_users())
    if historical is None:
        historical=list(User.objects.filter(profile__role='call_center',profile__country__code='IR').select_related('profile'))
    eligible={u.pk:u for u in list(historical)+active}
    if labels is None:
        labels={u.pk:norm(finance_flower_display_name(u)) for u in eligible.values()}
    matches=[u for u in eligible.values() if label and labels.get(u.pk)==label]
    match=matches[0] if len(matches)==1 else None
    choices=list(active)
    if match and match.pk not in {u.pk for u in choices}:
        choices.append(match)
    return choices,match

def crm_month_rows(day):
    if not (MONTH_START<=day<MONTH_END): return {}
    from .verified_flower_sales import decision_valid
    start,end=boundaries()
    rows=list(FinancialTransaction.objects.filter(source='crm',entry_type='inc',
        review_status='approved',amount__gt=0,occurred_at__gte=start,occurred_at__lt=end,
        branch__country__code='IR').exclude(sale_reason='skin_care')
        .exclude(external_id__isnull=True).exclude(external_id='').select_related('branch__country'))
    # A same-day, same-name, same-branch, same-amount manual receipt may be the
    # same payment. Keep it out of CRM attribution until separately reconciled.
    manual=FinancialTransaction.objects.filter(source='manual',entry_type='inc',review_status='approved',
        amount__gt=0,occurred_at__gte=start,occurred_at__lt=end,branch__country__code='IR').values(
        'branch_id','amount','person_name','occurred_at')
    def key(branch,amount,name,at):
        name=norm(name)
        return (branch,amount,name,timezone.localtime(at).date()) if name else None
    manual_keys={key(m['branch_id'],m['amount'],m['person_name'],m['occurred_at']) for m in manual}
    decisions={d.receipt_id:d for d in FlowerAttributionDecision.objects.filter(receipt_id__in=[r.pk for r in rows]).select_related('flower__profile')}
    result={}
    for row in rows:
        possible_duplicate=key(row.branch_id,row.amount,row.person_name,row.occurred_at)
        # No guessing when a duplicate or source mismatch exists.
        reason='crm_source'
        if not source_consistent(row): reason='crm_inconsistent'
        elif possible_duplicate and possible_duplicate in manual_keys: reason='crm_duplicate'
        d=decisions.get(row.pk)
        if reason=='crm_source' and decision_valid(d,row):
            result[row.pk]=(row,d.flower,'','crm_approved')
        else:
            result[row.pk]=(row,None,'',reason)
    return result
