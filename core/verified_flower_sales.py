"""Conservative pilot: verified receipts, not commission or official target credit.

Read only. Do not infer attribution from operator selection, a patient's name,
current assignment, the payment recorder, or an unlinked phone match.
"""
from collections import Counter, defaultdict
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from .call_center_identity import call_center_display_name
from .models import VisitAppointment, normalize_lead_phone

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
}


def verified_flower_sales(receipts):
    """Partition qualifying approved, non-deposit receipts exactly once.

    The input must already be scoped by the requesting manager and date. A
    missing/conflicting link is never silently assigned. Using receipt IDs and
    distinct canonical phone numbers separates payments from unique clients.
    """
    rows = list(receipts.filter(entry_type='inc', review_status='approved',
                                amount__gt=0)
                .exclude(sale_reason='skin_care')
                .exclude(Q(raw_data__has_key='payment_kind') & Q(raw_data__payment_kind='call_center_deposit'))
                .exclude(Q(sale_origin='afsariyeh') &
                         (Q(description__icontains='بیعانه') | Q(service__icontains='بیعانه')))
                .select_related('appointment__lead__first_appointment_by__profile',
                                'appointment__branch')
                .distinct().order_by('pk'))
    lead_ids = {r.appointment.lead_id for r in rows
                if r.appointment_id and r.appointment.lead_id}
    first = {}
    for appointment in VisitAppointment.objects.filter(
            lead_id__in=lead_ids, source='call_center', created_by__isnull=False
    ).select_related('created_by__profile').order_by('created_at', 'pk'):
        first.setdefault(appointment.lead_id, appointment)

    def fingerprint(r):
        tracking = ''.join(str(r.tracking_number or '').split())
        return (r.branch_id, r.payment_method, r.amount, tracking) if tracking else None

    repeats = Counter(fingerprint(r) for r in rows if fingerprint(r))
    provisional = []
    rejected = []
    for r in rows:
        a = r.appointment
        reason = None
        phone = ''
        owner = None
        if fingerprint(r) and repeats[fingerprint(r)] > 1:
            reason = 'duplicate'
        elif not a or not a.lead_id:
            reason = 'direct'
        elif a.status not in ('arrived', 'completed') or a.branch_id != r.branch_id:
            reason = 'visit'
        else:
            lead = a.lead
            booking = first.get(lead.pk)
            owner = lead.first_appointment_by
            if not owner or not booking or getattr(getattr(owner, 'profile', None), 'role', None) != 'call_center':
                reason = 'missing'
            elif booking.created_by_id != owner.pk or (
                r.call_center_owner_id and r.call_center_owner_id != owner.pk
            ):
                reason = 'conflict'
            else:
                phone = normalize_lead_phone(a.phone)
                # Exact canonical number; no name matching or reassignment.
                if not phone or len(phone) < 10 or phone != normalize_lead_phone(lead.phone) or phone != normalize_lead_phone(booking.phone):
                    reason = 'conflict'
                elif (booking.created_at > r.created_at or a.created_at > r.created_at
                      or lead.created_at > booking.created_at
                      or timezone.localtime(booking.created_at).date() > timezone.localtime(r.occurred_at).date()
                      or a.appointment_date > timezone.localtime(r.occurred_at).date()
                      or (a.reception_arrived_at and a.reception_arrived_at > r.created_at)):
                    reason = 'chronology'
        if reason:
            rejected.append((r, reason))
        else:
            provisional.append((r, owner, phone))

    owners_by_phone = defaultdict(set)
    for _, owner, phone in provisional:
        owners_by_phone[phone].add(owner.pk)

    by_owner = {}
    for r, owner, phone in provisional:
        if len(owners_by_phone[phone]) > 1:
            rejected.append((r, 'multiple'))
            continue
        item = by_owner.setdefault(owner.pk, {
            'name': call_center_display_name(owner), 'amount': ZERO,
            'phones': set(), 'receipt_count': 0,
        })
        item['amount'] += r.amount
        item['phones'].add(phone)
        item['receipt_count'] += 1

    result = []
    for owner_id, item in by_owner.items():
        result.append({'owner_id': owner_id, 'name': item['name'],
                       'amount_m': round(item['amount'] / MILLION, 2),
                       'receipt_count': item['receipt_count'],
                       'client_count': len(item['phones'])})
    result.sort(key=lambda x: (-x['amount_m'], x['owner_id']))
    summary = defaultdict(lambda: {'count': 0, 'amount': ZERO})
    for r, reason in rejected:
        summary[reason]['count'] += 1
        summary[reason]['amount'] += r.amount
    credited = sum((i['amount'] for i in by_owner.values()), ZERO)
    withheld = sum((r.amount for r, _ in rejected), ZERO)
    return {
        'flowers': result,
        'attributed_m': round(credited / MILLION, 2),
        'unattributed_m': round(withheld / MILLION, 2),
        'excluded': [{'reason': REASONS[key], 'count': val['count'],
                      'amount_m': round(val['amount'] / MILLION, 2)}
                     for key, val in sorted(summary.items())],
        # IDs only; no extra patient details disclosed in the summary.
        'review_rows': [{'id': r.pk, 'reason': REASONS[reason],
                         'amount_m': round(r.amount / MILLION, 2)}
                        for r, reason in sorted(rejected, key=lambda x: x[0].pk, reverse=True)[:100]],
        'review_count': len(rejected),
        'input_count': len(rows),
    }
