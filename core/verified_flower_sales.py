"""Receipt-level attribution. No writes to the financial ledger or payroll."""
from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
import json

from django.db.models import Q
from django.utils import timezone

from .call_center_identity import finance_flower_display_name, finance_arghavan_id
from .models import FinancialTransaction, VisitAppointment, FlowerAttributionDecision, normalize_lead_phone

ZERO = Decimal('0')
MILLION = Decimal('10000000')
REASONS = {
    'direct': 'بدون نوبت و لید مستند',
    'missing': 'سابقه اولین نوبت گل موجود نیست',
    'conflict': 'مغایرت مالک گل یا شماره مراجعه‌کننده',
    'visit': 'نوبت یا شعبه تأییدشده نیست',
    'chronology': 'زمان ثبت نوبت با دریافت سازگار نیست',
    'duplicate': 'رسید مشابه؛ نیازمند بررسی',
    'multiple': 'چند گل برای یک شماره؛ نیازمند بررسی',
    'stale': 'سند پس از تأیید تغییر کرده؛ بررسی دوباره لازم است',
    'pending': 'گل پیشنهادی؛ منتظر تأیید مدیریت',
    'rejected': 'انتساب پیشنهادی رد شده',
}


def candidate_receipts(receipts):
    return (receipts.filter(source='manual', entry_type='inc', review_status='approved', amount__gt=0)
            .exclude(sale_reason='skin_care')
            .exclude(Q(raw_data__has_key='payment_kind') & Q(raw_data__payment_kind='call_center_deposit'))
            .exclude(Q(sale_origin='afsariyeh') &
                     (Q(description__icontains='بیعانه') | Q(service__icontains='بیعانه'))))


def receipt_snapshot(r, *, expected_approved=False):
    # Changing a receipt's financial identity invalidates the prior decision.
    values = [r.pk, str(r.amount), r.branch_id, r.appointment_id, r.call_center_owner_id,
              r.recorded_by_id, r.occurred_at.isoformat(), r.source, r.entry_type,
              "approved" if expected_approved else r.review_status, r.sale_reason, r.sale_origin, r.person_name,
              r.patient_ref, r.tracking_number, r.payment_method, r.description,
              r.service, str(r.receipt_image or ''), r.external_id]
    if r.source=='crm':
        raw=r.raw_data if isinstance(r.raw_data,dict) else {}
        values += [raw.get(k) for k in ('گل','تاریخ فیش پرداختی','مبلغ فیش پرداختی','نحوه پرداخت فیش')]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def is_flower(owner):
    if owner is None:
        return False
    return (getattr(getattr(owner, 'profile', None), 'role', None) == 'call_center'
            or owner.pk == finance_arghavan_id())


def decision_valid(decision, r):
    return bool(decision and decision.status == 'approved' and decision.reviewed_by_id
                and decision.reviewed_at and decision.receipt_snapshot == receipt_snapshot(r)
                and is_flower(decision.flower))


def classify_flower_receipts(receipts, *, include_decisions=True):
    """Return {receipt_id: (receipt, owner, canonical phone, status/reason)}.

    Duplicate detection is performed before manual decisions; a receipt is
    counted at most once. Pending/rejected decisions never grant credit.
    """
    rows = list(candidate_receipts(receipts)
                .select_related('appointment__lead__first_appointment_by__profile',
                                'appointment__branch')
                .distinct().order_by('pk'))
    lead_ids = {r.appointment.lead_id for r in rows if r.appointment_id and r.appointment.lead_id}
    first = {}
    for appointment in VisitAppointment.objects.filter(
            lead_id__in=lead_ids, source='call_center', created_by__isnull=False
    ).select_related('created_by__profile').order_by('created_at', 'pk'):
        first.setdefault(appointment.lead_id, appointment)
    decisions = {d.receipt_id:d for d in FlowerAttributionDecision.objects.filter(
        receipt_id__in=[r.pk for r in rows]).select_related('flower__profile')} if include_decisions else {}

    def fingerprint(r):
        tracking = ''.join(str(r.tracking_number or '').split())
        return (r.branch_id, r.payment_method, r.amount, tracking) if tracking else None

    repeats = Counter(fingerprint(r) for r in rows if fingerprint(r))
    result = {}
    for r in rows:
        a = r.appointment
        reason = None
        phone = ''
        owner = None
        if fingerprint(r) and repeats[fingerprint(r)] > 1:
            reason = 'duplicate'
        elif a and (a.status not in ('arrived', 'completed') or a.branch_id != r.branch_id):
            reason = 'visit'
        elif not a or not a.lead_id:
            reason = 'direct'
        else:
            lead = a.lead
            booking = first.get(lead.pk)
            owner = lead.first_appointment_by
            if not owner or not booking or not is_flower(owner):
                reason = 'missing'
            elif booking.created_by_id != owner.pk or (r.call_center_owner_id and r.call_center_owner_id != owner.pk):
                reason = 'conflict'
            else:
                phone = normalize_lead_phone(a.phone)
                if not phone or len(phone) < 10 or phone != normalize_lead_phone(lead.phone) or phone != normalize_lead_phone(booking.phone):
                    reason = 'conflict'
                elif (booking.created_at > r.created_at or a.created_at > r.created_at
                      or lead.created_at > booking.created_at
                      or timezone.localtime(booking.created_at).date() > timezone.localtime(r.occurred_at).date()
                      or a.appointment_date > timezone.localtime(r.occurred_at).date()
                      or (a.reception_arrived_at and a.reception_arrived_at > r.created_at)):
                    reason = 'chronology'
        decision = decisions.get(r.pk)
        if reason not in ('duplicate', 'visit', 'chronology') and decision_valid(decision, r):
            # If a linked appointment has a telephone, an approval must match it.
            expected = normalize_lead_phone(a.phone) if a else ''
            if not expected or expected == decision.phone:
                owner, phone, reason = decision.flower, decision.phone, None
                result[r.pk] = (r, owner, phone, 'manual')
                continue
        if decision and decision.status in ('pending','rejected') and reason not in ('duplicate','visit','chronology'):
            # A manually proposed association must not credit an automatic owner
            # while waiting for, or after refusal of, the executive's decision.
            reason=decision.status
        if decision and decision.status=='approved' and reason not in ('duplicate','visit','chronology'):
            # Never silently fall back to a different flower after a signed
            # exception has become stale.
            reason='stale'
        result[r.pk] = (r, None if reason else owner, phone, reason or 'automatic')

    owners_by_phone = defaultdict(set)
    for _, owner, phone, _ in result.values():
        if owner and phone:
            owners_by_phone[phone].add(owner.pk)
    for key, (r, owner, phone, status) in list(result.items()):
        if owner and len(owners_by_phone[phone]) > 1:
            result[key] = (r, None, phone, 'multiple')
    return result


def verified_flower_sales(receipts):
    by_owner = {}
    rejected = []
    rows = classify_flower_receipts(receipts)
    for r, owner, phone, reason in rows.values():
        if not owner:
            rejected.append((r, reason))
            continue
        item = by_owner.setdefault(owner.pk, {'name':finance_flower_display_name(owner), 'amount':ZERO,
                                              'phones':set(), 'receipt_count':0})
        item['amount'] += r.amount
        if phone:
            item['phones'].add(phone)  # unknown identity is not a distinct verified client
        item['receipt_count'] += 1
    result = [{'owner_id': owner_id, 'name': item['name'],
               'amount_m': round(item['amount'] / MILLION, 2),
               'receipt_count': item['receipt_count'], 'client_count': len(item['phones'])}
              for owner_id, item in by_owner.items()]
    result.sort(key=lambda x: (-x['amount_m'], x['owner_id']))
    summary = defaultdict(lambda: {'count': 0, 'amount': ZERO})
    for r, reason in rejected:
        summary[reason]['count'] += 1
        summary[reason]['amount'] += r.amount
    return {
        'flowers': result,
        'attributed_m': round(sum((i['amount'] for i in by_owner.values()), ZERO) / MILLION, 2),
        'unattributed_m': round(sum((r.amount for r, _ in rejected), ZERO) / MILLION, 2),
        'excluded': [{'reason':REASONS[key], 'count':val['count'],
                      'amount_m':round(val['amount']/MILLION,2)} for key,val in sorted(summary.items())],
        'review_rows': [{'id':r.pk,'reason':REASONS[reason], 'amount_m':round(r.amount/MILLION,2)}
                        for r,reason in sorted(rejected,key=lambda x:x[0].pk,reverse=True)[:100]],
        'review_count':len(rejected), 'input_count':len(rows),
    }


def monthly_classification(day):
    from datetime import datetime, time
    from .jalali import gregorian_to_jalali, jalali_to_gregorian
    y,m,_=gregorian_to_jalali(day.year,day.month,day.day)
    ny,nm=(y+1,1) if m==12 else (y,m+1)
    start=timezone.make_aware(datetime(*jalali_to_gregorian(y,m,1)))
    end=timezone.make_aware(datetime(*jalali_to_gregorian(ny,nm,1)))
    return classify_flower_receipts(FinancialTransaction.objects.filter(
        branch__country__code='IR', occurred_at__gte=start, occurred_at__lt=end))


def pilot_start():
    from datetime import datetime
    return timezone.make_aware(datetime(2026,12,22))


def effective_owner_expression(start, end):
    """SQL projection for the income matrix and filters; no ledger mutation.

    Preserve pre-pilot periods and separately classified deposits. During the
    pilot, every approved receipt is allocated using precisely the target rule.
    """
    from datetime import timedelta
    from django.conf import settings
    from django.db.models import Case, When, Value, IntegerField
    from django.db.models.functions import Coalesce
    legacy=Coalesce('call_center_owner_id','appointment__lead__first_appointment_by_id')
    if not settings.CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED or end<=pilot_start():
        return Case(When(sale_reason='skin_care',then=Value(None)), default=legacy, output_field=IntegerField())
    groups=defaultdict(list)
    day=timezone.localtime(max(start,pilot_start())).date()
    last=timezone.localtime(end-timedelta(microseconds=1)).date()
    from .jalali import gregorian_to_jalali, jalali_to_gregorian
    from datetime import date
    while day<=last:
        from .crm_dey_attribution import crm_month_rows
        classifications=monthly_classification(day)
        classifications.update(crm_month_rows(day))
        for row,owner,phone,reason in classifications.values():
            if owner and start<=row.occurred_at<end:
                groups[owner.pk].append(row.pk)
        y,m,_=gregorian_to_jalali(day.year,day.month,day.day)
        ny,nm=(y+1,1) if m==12 else (y,m+1)
        day=date(*jalali_to_gregorian(ny,nm,1))
    deposit=(Q(raw_data__has_key='payment_kind') & Q(raw_data__payment_kind='call_center_deposit')) | (
        Q(sale_origin='afsariyeh') & (Q(description__icontains='بیعانه') | Q(service__icontains='بیعانه')))
    clauses=[When(sale_reason='skin_care',then=Value(None)),
             When(occurred_at__lt=pilot_start(),then=legacy),
             When(deposit,then=legacy)]
    clauses += [When(pk__in=ids,then=Value(owner_id)) for owner_id,ids in groups.items()]
    return Case(*clauses,default=Value(None),output_field=IntegerField())
