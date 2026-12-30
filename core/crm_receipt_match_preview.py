"""Read-only, one-to-one *candidate* accounting reconciliation.

No auto-pairing, deduplication, record changes or import permissions. Source
CustomerId must map to a single verified Staff patient, not merely a name.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import re
from zoneinfo import ZoneInfo
from django.db.models import BooleanField, Case, Q, Value, When
from django.utils import timezone
from .finance_payment_methods import canonical_payment_method
from .models import FinancialTransaction, lead_phone_variants, normalize_lead_phone

TEHRAN = ZoneInfo('Asia/Tehran')
RIAL_MAX = Decimal('9999999999999999.99')

def _day(raw):
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',raw or ''):
        return None
    try:
        d=date.fromisoformat(raw)
    except ValueError:
        return None
    return d if 1900<=d.year and d<=timezone.localtime(timezone.now(),TEHRAN).date() else None

def _rial(raw):
    if not re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)',raw or ''):
        return None
    digits=raw.replace(',','').lstrip('0')
    if not digits or len(digits)>15:return None
    amount=Decimal(digits)*10
    return amount if 0<amount<=RIAL_MAX else None

def _receipt_key(v):
    return v['CustomerId'],_day(v['تاریخ فیش پرداختی']),_rial(v['مبلغ فیش پرداختی'])

def candidate_preview(finance, *, verified, branch_countries, resolved_methods, known_methods):
    """Return one diagnostic per original input row, plus privacy-safe counts.

    verified maps source code to its exact, identity-checked current PatientProfile.
    Do not infer identity by name. Source group key never contains branch/method.
    """
    row_num_count=Counter(n for n,_,_ in finance)
    entries=[]
    groups=defaultdict(list)
    for n,v,errors in finance:
        code,day,amount=_receipt_key(v)
        status=''
        error_fields={str(e).split(':',1)[0].strip() for e in errors}
        # A numeric ID with an unsafe Excel format can retain identical text;
        # that text must not bypass the parser's identity warning. Optional
        # payment method/service/name errors are not primary match-key errors.
        identity_error=bool({'CustomerId','قالب عددی شناسه نیازمند بررسی'}&error_fields)
        date_amount_error=bool({'تاریخ فیش پرداختی','مبلغ فیش پرداختی'}&error_fields)
        country=branch_countries.get(v['کلینیک'])
        if n<2 or row_num_count[n]!=1:
            status='source_row_hold'
        elif code not in verified or identity_error:
            status='identity_hold'
        elif not day or amount is None or date_amount_error:
            status='date_amount_hold'
        elif country!='IR' or 'کلینیک' in error_fields:
            status='non_iran_hold' if country and country!='IR' else 'source_location_hold'
        row={'row_index':n,'status':status,'source_group_rows':[],'source_group_size':0,
             'candidate_count':0,'approved_count':0,'unapproved_count':0,'cancelled_count':0,
             'identity_conflict_count':0,'candidate_non_ir_count':0,'candidate_unknown_country_count':0,
             'branch_match_count':None,'method_match_count':None}
        entries.append(row)
        if not status:
            groups[(code,day,amount)].append((row,v))
    if not groups:
        return entries,_summary(entries,groups,{})
    # One direct reference, a structured patient reference for deposits only,
    # or appointment phone of already verified unique patient; never a name.
    codes={code for code,_,_ in groups}
    patient_refs={f'patient:{verified[code].pk}':code for code in codes}
    phone_codes=defaultdict(set)
    phone_variants=set()
    for code in codes:
        phone=normalize_lead_phone(verified[code].phone)
        phone_codes[phone].add(code)
        phone_variants.update(lead_phone_variants(phone))
    dates=[d for _,d,_ in groups]
    start=datetime.combine(min(dates),time.min,tzinfo=TEHRAN)
    end=datetime.combine(max(dates)+timedelta(days=1),time.min,tzinfo=TEHRAN)
    amounts={a for _,_,a in groups}
    # Narrow read-only projection: no raw names, account/card/receipt/notes.
    records=(FinancialTransaction.objects.filter(entry_type='inc',occurred_at__gte=start,occurred_at__lt=end,
                    amount__in=amounts)
             .filter(Q(patient_ref__in=codes|set(patient_refs))|Q(appointment__phone__in=phone_variants))
             .annotate(deposit_marker=Case(When(source='manual',raw_data__payment_kind='call_center_deposit',then=Value(True)),
                         default=Value(False),output_field=BooleanField()))
             .values('pk','source','patient_ref','appointment_id','appointment__phone','appointment__lead__crm_id',
                     'occurred_at','amount','review_status','branch__name','branch__country__code','payment_method','deposit_marker'))
    matches=defaultdict(dict)
    conflicts=defaultdict(set)
    non_ir=defaultdict(set)
    unknown_country=defaultdict(set)
    for item in records.iterator(chunk_size=200):
        if timezone.is_naive(item['occurred_at']):
            continue  # no guessed timezone
        day=timezone.localtime(item['occurred_at'],TEHRAN).date()
        amount=item['amount']
        direct=set()
        ref=item['patient_ref']
        if item['deposit_marker']:
            # Numeric appointment deposit refs are lead PKs, not CRM IDs.
            if ref in patient_refs:
                direct.add(patient_refs[ref])
        elif ref in codes:
            direct.add(ref)
        appt=set()
        if item['appointment_id']:
            phone=normalize_lead_phone(item['appointment__phone'])
            appt=phone_codes.get(phone,set())
        linked=direct|appt
        if not linked:
            continue
        lead_code=item['appointment__lead__crm_id']
        # A conflicting explicit ref, linked phone, or lead code must not attach
        # the same Staff payment to two source customers.
        contradiction=(len(linked)!=1 or
                       (item['appointment_id'] and direct and direct!=appt) or
                       (item['source']=='crm' and not direct) or
                       (item['appointment_id'] and not item['deposit_marker'] and not direct and
                        re.fullmatch(r'[A-Za-z0-9._-]{1,120}',ref or '')) or
                       (item['appointment_id'] and lead_code and lead_code not in linked))
        for code in linked:
            key=(code,day,amount)
            if key not in groups:
                continue
            if contradiction:
                conflicts[key].add(item['pk'])
            else:
                country=item['branch__country__code']
                if country!='IR':
                    # A different/unknown ledger country is not an Iranian
                    # candidate, even with exact identity/date/amount. Count
                    # it separately and hold the group for location review.
                    if item['branch__country__code']:
                        non_ir[key].add(item['pk'])
                    else:
                        unknown_country[key].add(item['pk'])
                else:
                    matches[key][item['pk']]=item
    for key,source in groups.items():
        candidates=matches[key]
        active=[r for r in candidates.values() if r['review_status']!='cancelled']
        approved=sum(r['review_status']=='approved' for r in active)
        cancelled=sum(r['review_status']=='cancelled' for r in candidates.values())
        indices=[row['row_index'] for row,_ in source]
        size=len(source);count=len(active)
        for row,v in source:
            row.update(source_group_rows=indices,source_group_size=size,candidate_count=count,
                       approved_count=approved,unapproved_count=count-approved,cancelled_count=cancelled,
                       identity_conflict_count=len(conflicts[key]),
                       candidate_non_ir_count=len(non_ir[key]),
                       candidate_unknown_country_count=len(unknown_country[key]))
            if conflicts[key]:
                row['status']='identity_link_hold'
            elif non_ir[key] or unknown_country[key]:
                row['status']='candidate_location_hold'
            elif size>1:
                row['status']='shared_key_group_review'
            elif count>1:
                row['status']='multiple_candidates'
            elif count==1:
                row['status']='one_candidate'
            else:
                row['status']='zero_candidates'
            # Informational only: neither method nor branch can decide linkage.
            if v['کلینیک'] in branch_countries:
                row['branch_match_count']=sum(r['branch__name']==v['کلینیک'] for r in active)
            resolved=resolved_methods.get(row['row_index'])
            if resolved in known_methods:
                row['method_match_count']=sum(canonical_payment_method(r['payment_method'])==resolved for r in active)
    return entries,_summary(entries,groups,matches)

def _summary(entries,groups,matches):
    distinct={pk for records in matches.values() for pk,r in records.items() if r['review_status']!='cancelled'}
    return {'statuses':dict(Counter(r['status'] for r in entries)),
            'source_rows':len(entries),'source_groups':len(groups),
            'shared_source_groups':sum(len(v)>1 for v in groups.values()),
            'distinct_active_candidates':len(distinct)}

LABELS={
 'source_row_hold':'شماره سطر مبهم؛ بررسی ساختار',
 'identity_hold':'هویت پرونده فعلی هنوز قطعی نیست',
 'date_amount_hold':'تاریخ فیش یا مبلغ تومانی معتبر نیست',
 'non_iran_hold':'شعبه خارج ایران؛ تقویم جدا',
 'source_location_hold':'کشور شعبه منبع ایران تأیید نشده',
 'candidate_location_hold':'دریافت هم‌کلید خارج ایران یا کشور نامشخص؛ بررسی دستی',
 'identity_link_hold':'اتصال مالی متعارض؛ بررسی دستی',
 'shared_key_group_review':'چند فیش منبع با کلید مشترک؛ تخصیص دستی',
 'multiple_candidates':'چند دریافت مشابه؛ بررسی دستی',
 'one_candidate':'یک دریافت احتمالی؛ نیازمند تأیید',
 'zero_candidates':'دریافت دقیق شناسایی نشد؛ بدون حکم ثبت',
}
