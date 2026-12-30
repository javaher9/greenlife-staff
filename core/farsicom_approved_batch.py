"""Private proposal for explicitly reviewed Excel migration. No automatic sync.
No production call is made unless an authorized owner explicitly applies the
exact approved plan. No lead, appointment, SMS, account or branch creation.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json,re,os
from zoneinfo import ZoneInfo
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone
from .crm_batch_preview import read_rows, FINANCE, REQUIRED, present, profile_decision
from .farsicom_import import COLUMNS, Evidence, SourceRow, archive_key, name_key, normalized
from .finance_payment_methods import canonical_payment_method
from .crm_scoped_payment_mapping import manifest_rule, resolve_historical_method
from .lead_contacts import valid_phone, lock_numbers
from .models import AuditLog, Branch, FinancialTransaction, PatientProfile, lead_phone_variants, normalize_lead_phone

TEHRAN=ZoneInfo('Asia/Tehran')
MAX_BATCH=50
MAX_RECEIPTS=500
MANIFEST_LIMIT=500_000
RIAL_MAX=Decimal('9999999999999999.99')

def digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def apply_enabled():
    # Technical deployment alone never enables real import.
    return getattr(settings,'CRM_APPROVED_BATCH_APPLY_ENABLED',os.getenv('CRM_APPROVED_BATCH_APPLY_ENABLED','0')=='1') is True

def allowed_actor(actor):
    # Executive role / superuser alone is never authorization to import.
    configured=getattr(settings,'CRM_APPROVED_BATCH_APPLY_USERNAMES',
                       os.getenv('CRM_APPROVED_BATCH_APPLY_USERNAMES',''))
    if not isinstance(configured,str):
        return False
    usernames={value.strip() for value in configured.split(',') if value.strip()}
    return bool(actor and actor.is_active and actor.is_staff and
        actor.get_username() in usernames and
        actor.has_perms(['core.add_patientprofile','core.change_patientprofile','core.add_financialtransaction']))

def validate_manifest(raw,profile_raw,finance_raw):
    if not raw or len(raw)>MANIFEST_LIMIT:raise ValueError('مانیفست معتبر و محدود لازم است.')
    def no_duplicate_keys(pairs):
        result={}
        for k,v in pairs:
            if k in result:raise ValueError('duplicate manifest key')
            result[k]=v
        return result
    try:m=json.loads(raw,object_pairs_hook=no_duplicate_keys)
    except (ValueError,UnicodeError):raise ValueError('مانیفست JSON نامعتبر است.')
    expected={'schema','profile_sha256','finance_sha256','amount_unit','source_ids_authorized',
              'selected_customer_ids','profile_home_branches','receipt_date_start','receipt_date_end','receipts'}
    if not isinstance(m,dict) or set(m)-{'historical_payment_mapping'}!=expected or m.get('schema')!=1 or m.get('source_ids_authorized') is not True:
        raise ValueError('طرح شناسه فیش و مجوز منبع باید صریح باشد.')
    if (m['profile_sha256']!=sha256(profile_raw).hexdigest() or m['finance_sha256']!=sha256(finance_raw).hexdigest()
        or m['amount_unit']!='TOMAN'):
        raise ValueError('هش فایل یا واحد تومان با طرح تأییدشده یکسان نیست.')
    mapping=manifest_rule(m,profile_raw,finance_raw)
    try:
        start=date.fromisoformat(m['receipt_date_start']);end=date.fromisoformat(m['receipt_date_end'])
    except (ValueError,TypeError):raise ValueError('بازه میلادی بررسی‌شده لازم است.')
    if start>end or end>timezone.localdate():raise ValueError('بازه تاریخی معتبر لازم است.')
    ids=m['selected_customer_ids']
    if not isinstance(ids,list) or not 1<=len(ids)<=MAX_BATCH or any(not isinstance(x,str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,120}',x) for x in ids) or len(set(ids))!=len(ids):
        raise ValueError('فهرست شناسه‌های مشتری باید صریح و یکتا باشد.')
    homes=m['profile_home_branches']
    if not isinstance(homes,dict) or set(homes)!=set(ids) or any(not isinstance(v,str) or not v.strip() or len(v)>100 for v in homes.values()):
        raise ValueError('شعبه پرونده برای هر مشتری باید جداگانه بررسی و ثبت شود.')
    records=m['receipts']
    if not isinstance(records,list) or not 1<=len(records)<=MAX_RECEIPTS:
        raise ValueError('ردیف‌های فیش باید صریح و محدود باشند.')
    by_row={}
    external=set()
    for r in records:
        if not isinstance(r,dict) or set(r)!={'row','row_sha256','external_id','evidence_ref','source_id_verified','identity_reviewed','method_reviewed','duplicate_resolution'}:
            raise ValueError('ستون‌های مانیفست فیش ناقص یا اضافه است.')
        n=r['row'];eid=r['external_id'];proof=r['evidence_ref']
        if type(n) is not int or n<2 or n in by_row or not isinstance(eid,str) or len(eid)>120 or eid in external or not re.fullmatch(r'(?:glapi:[A-Za-z0-9._-]+:[A-Za-z0-9._-]+|farsicom-receipt:[A-Za-z0-9._-]+)',eid):
            raise ValueError('شناسه یکتای فیش رسمی، نه هش مبلغ/نام، لازم است.')
        if not isinstance(r['row_sha256'],str) or not re.fullmatch(r'[0-9a-f]{64}',r['row_sha256']):
            raise ValueError('اثر انگشت ردیف لازم است.')
        if not isinstance(proof,str) or not re.fullmatch(r'[A-Za-z0-9._:-]{1,100}',proof):
            raise ValueError('مرجع بررسی مبدأ/تطبیق لازم است.')
        if not all(r[k] is True for k in ('source_id_verified','identity_reviewed','method_reviewed')) or r['duplicate_resolution'] not in ('not_duplicate','confirmed_distinct'):
            raise ValueError('شناسه، هویت، روش و وضع تکرار باید جداگانه بررسی شوند.')
        by_row[n]=r;external.add(eid)
    return set(ids),by_row,homes,start,end,mapping

def receipt_row_digest(values):
    return digest({k:values[k] for k in FINANCE})

def _profile_rows(profile_raw,selected):
    rows=read_rows(profile_raw,COLUMNS,required_columns=COLUMNS[:-1])
    ids=Counter(v['کد مشتری'] for _,v,_ in rows)
    cases=Counter(archive_key(v['شماره پرونده']) for _,v,_ in rows)
    phones={};phone_counts=Counter()
    for n,v,_ in rows:
        try:
            p=valid_phone(v['موبایل'])
            if not re.fullmatch(r'09[0-9]{9}',p):raise ValueError
            phones[n]=p;phone_counts[p]+=1
        except (ValidationError,ValueError):pass
    picked=[];issues=[]
    for n,v,errors in rows:
        code=v['کد مشتری']
        if code not in selected:continue
        phone=phones.get(n,'')
        if (errors or ids[code]!=1 or not phone or phone_counts[phone]!=1 or cases[archive_key(v['شماره پرونده'])]!=1
            or not present(v['نام']) or len(v['نام'])>140 or not present(v['شماره پرونده']) or len(v['شماره پرونده'])>64):
            issues.append({'type':'profile','row':n,'reason':'شناسه، پرونده یا موبایل یکتا/معتبر نیست.'})
            continue
        land=''
        if present(v['تلفن']):
            try:land=valid_phone(v['تلفن'])
            except ValidationError:pass
            if not re.fullmatch(r'0[1-8][0-9]{9}',land):land=''
        picked.append(SourceRow(n,code,v['نام'],v['شماره پرونده'],phone,land))
    if {r.code for r in picked}!=selected and not issues:
        issues.append({'type':'profile','row':0,'reason':'شناسه انتخابی در فایل مشتری نیست.'})
    return picked,issues

def _profile_plan(rows,homes,branches):
    ev=Evidence(rows)
    plans={};issues=[]
    for row in rows:
        status,notes=profile_decision(row,ev)
        patients=ev.patients[row.number]
        # Batch writer is stricter than report: no name conflicts/transitions by
        # secondary name alone, no ID spelling rewrite and no other financial code.
        if status=='نیازمند بررسی' or any(m[0]==row.code and m[2]!='crm' and m[1] and name_key(m[1])!=name_key(row.name)
                                       for m in ev.money[row.number]):
            issues.append({'type':'profile','row':row.number,'reason':'تعارض هویت موجود؛ تطبیق دستی لازم است.'});continue
        p=patients[0] if len(patients)==1 else None
        if p and p.crm_id and p.crm_id!=row.code:
            issues.append({'type':'profile','row':row.number,'reason':'کد ذخیره‌شده دقیقاً یکسان نیست.'});continue
        home=branches.get(homes[row.code],[])
        if len(home)!=1:
            issues.append({'type':'profile','row':row.number,'reason':'شعبه پرونده فعال و یکتا تأیید نشده است.'});continue
        if p and p.home_branch_id and p.home_branch_id!=home[0].pk:
            issues.append({'type':'profile','row':row.number,'reason':'شعبه پرونده موجود با طرح بررسی‌شده فرق دارد.'});continue
        changes={'crm_id':row.code,'case_number':row.case,'farsicom_status':'won','home_branch_id':home[0].pk}
        if row.landline:changes['landline']=row.landline
        if p:
            if p.farsicom_status not in (None,'','won'):issues.append({'type':'profile','row':row.number,'reason':'وضعیت پرونده متعارض است.'});continue
            if not p.full_name:changes['full_name']=row.name
            changes={k:v for k,v in changes.items() if not getattr(p,k)}
            action='fill' if changes else 'unchanged'
        else:
            changes.update(full_name=row.name,phone=row.phone);action='create'
        plans[row.code]={'source':row,'patient':p,'action':action,'changes':changes,'version':p.updated_at.isoformat() if p else None}
    return plans,issues

def _day(raw):
    try:return date.fromisoformat(raw)
    except ValueError:return None

def _amount(raw):
    try:
        if not re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)',raw):return None
        toman=Decimal(raw.replace(',',''))
        if not toman.is_finite() or toman<=0 or toman!=toman.to_integral_value() or toman*10>RIAL_MAX:return None
        return toman,toman*10
    except (InvalidOperation,ValueError):return None

def _match_existing(tx,plan):
    return (tx.source=='crm' and tx.external_id==plan['external_id'] and tx.entry_type=='inc' and
        tx.review_status=='approved' and tx.branch_id==plan['branch'].pk and tx.patient_ref==plan['row'].code and
        tx.amount==plan['amount_rial'] and timezone.localtime(tx.occurred_at,TEHRAN).date()==plan['day'] and
        canonical_payment_method(tx.payment_method)==plan['method'] and tx.service==plan['service'] and
        name_key(tx.person_name)==name_key(plan['person_name']))

def _possible_receipts(plan):
    day=plan['day'];start=datetime.combine(day,time.min,tzinfo=TEHRAN);end=datetime.combine(day,time.max,tzinfo=TEHRAN)
    refs={plan['row'].code,plan['row'].phone,*lead_phone_variants(plan['row'].phone),plan['row'].name,plan['source']['مشتری']}
    refs.discard('')
    # Legacy data may store Toman without conversion. Treat either amount as a
    # candidate for manual review, never as proof. Exact existing external ID is
    # checked separately.
    qs=FinancialTransaction.objects.filter(entry_type='inc',occurred_at__gte=start,occurred_at__lte=end,
        amount__in=[plan['amount_toman'],plan['amount_rial']]).exclude(review_status='cancelled').select_related('appointment')
    names={name_key(plan['row'].name),name_key(plan['source']['مشتری'])}-{''}
    return [t.pk for t in qs if t.patient_ref in refs or name_key(t.patient_ref) in names or name_key(t.person_name) in names or
            (t.appointment_id and normalize_lead_phone(t.appointment.phone)==plan['row'].phone)]

def preview_batch(profile_raw,finance_raw,manifest_raw):
    selected,manifest,homes,window_start,window_end,mapping=validate_manifest(manifest_raw,profile_raw,finance_raw)
    rows,issues=_profile_rows(profile_raw,selected)
    branches=defaultdict(list)
    for b in Branch.objects.filter(is_active=True):branches[b.name].append(b)
    profiles,conflicts=_profile_plan(rows,homes,branches) if rows else ({},[])
    issues+=conflicts
    finance=read_rows(finance_raw,FINANCE,required_columns=('CustomerId','کلینیک',*REQUIRED))
    picked=[(n,v,errors) for n,v,errors in finance if v['CustomerId'] in selected]
    if set(manifest)!={n for n,_,_ in picked}:
        issues.append({'type':'finance','row':0,'reason':'همه ردیف‌های مالی مشتری‌های انتخابی باید در مانیفست باشند.'})
    signatures=lambda v:(v['CustomerId'],_day(v['تاریخ فیش پرداختی']),_amount(v['مبلغ فیش پرداختی']),v['کلینیک'])
    sigs=Counter(signatures(v) for _,v,_ in picked)
    from .crm_income_archive import CRM_INCOME_CUTOVER, enabled as archive_enabled
    reason_by_label={name_key(label):key for key,label in FinancialTransaction.SALE_REASON}
    receipts=[]
    for n,v,errors in picked:
        entry=manifest.get(n);p=profiles.get(v['CustomerId']);day=_day(v['تاریخ فیش پرداختی']);amount=_amount(v['مبلغ فیش پرداختی']);branch=branches[v['کلینیک']]
        reasons=[]
        if not entry or entry['row_sha256']!=receipt_row_digest(v):reasons.append('اثر انگشت ردیف یا شناسه رسمی فیش نامعتبر است.')
        if not p:reasons.append('هویت مشتری هنوز تأیید نشده است.')
        if errors or not all(present(v[k]) for k in REQUIRED) or not day or not window_start<=day<=window_end or not amount:reasons.append('فیش، تاریخ یا مبلغ کامل و معتبر نیست.')
        if day and day>=CRM_INCOME_CUTOVER.date() and not archive_enabled():reasons.append('آرشیو از اول دی فعال نیست؛ ثبت درآمد CRM متوقف است.')
        if len(branch)!=1:reasons.append('شعبه فعال یکتا پیدا نشد.')
        service=v['پرداخت خدمات مرتبط'] if present(v['پرداخت خدمات مرتبط']) else ''
        sale_reason=reason_by_label.get(name_key(service),'') if service else ''
        if service and not sale_reason:reasons.append('علت دریافت موجود به دسته تأییدشده نرسید.')
        if len(v['نحوه پرداخت فیش'])>80 or len(v['پرداخت خدمات مرتبط'])>160 or len(v['مشتری'])>160:
            reasons.append('طول فیلد مجاز نیست.')
        if sigs[signatures(v)]>1 and (not entry or entry['duplicate_resolution']!='confirmed_distinct'):
            reasons.append('فیش‌های همسان تا اثبات شناسه‌های جداگانه متوقف‌اند.')
        if reasons:
            issues.extend({'type':'finance','row':n,'reason':x} for x in reasons);continue
        # Name is secondary only: manifest explicitly attests review; retain CRM
        # supplied name without overwriting the existing patient profile name.
        method,mapped=resolve_historical_method(v['نحوه پرداخت فیش'],mapping)
        plan={'number':n,'source':v,'row':p['source'],'day':day,'amount_toman':amount[0],'amount_rial':amount[1],
              'branch':branch[0],'method':method,'external_id':entry['external_id'],'scoped_payment_mapping':mapping if mapped else None,
              'service':service,'sale_reason':sale_reason,'person_name':v['مشتری'] if present(v['مشتری']) else p['source'].name,
              'evidence_ref':entry['evidence_ref'],'action':'create','existing_pk':None}
        tx=FinancialTransaction.objects.filter(source='crm',external_id=plan['external_id']).first()
        if tx:
            if _match_existing(tx,plan):
                plan['action']='unchanged';plan['existing_pk']=tx.pk
            else:
                issues.append({'type':'finance','row':n,'reason':'شناسه رسمی موجود با تاریخ، مبلغ یا هویت فایل تعارض دارد.'});continue
        elif _possible_receipts(plan):
            issues.append({'type':'finance','row':n,'reason':'رسید موجود احتمالی با هویت/تاریخ/مبلغ؛ ثبت دوباره ممنوع تا بررسی.'});continue
        receipts.append(plan)
    if {r['row'].code for r in receipts}!=selected:
        issues.append({'type':'finance','row':0,'reason':'برای همه مشتری‌های انتخابی رسید بررسی‌شده موجود نیست.'})
    # Fingerprint binds exact files, manifest, current profile identities/versions,
    # receipt actions, and all ambiguities. No raw content written to general logs.
    facts={'files':[sha256(profile_raw).hexdigest(),sha256(finance_raw).hexdigest(),sha256(manifest_raw).hexdigest()],
        'profiles':[(code,p['patient'].pk if p['patient'] else None,p['version'],p['action'],p['changes']) for code,p in sorted(profiles.items())],
        'receipts':[(r['number'],r['external_id'],r['branch'].pk,str(r['amount_rial']),r['day'].isoformat(),r['method'],r['action'],r['existing_pk']) for r in receipts],
        'issues':issues,'historical_payment_mapping':mapping}
    eligible_amounts=[_amount(v['مبلغ فیش پرداختی'])[0] for _,v,_ in picked
        if all(present(v[k]) for k in REQUIRED) and _amount(v['مبلغ فیش پرداختی']) is not None]
    source_total=sum(eligible_amounts,Decimal(0))
    candidate_total=sum((r['amount_toman'] for r in receipts),Decimal(0))
    create_total=sum((r['amount_toman'] for r in receipts if r['action']=='create'),Decimal(0))
    unchanged_total=sum((r['amount_toman'] for r in receipts if r['action']=='unchanged'),Decimal(0))
    before=sum((r['amount_toman'] for r in receipts if r['day']<CRM_INCOME_CUTOVER.date()),Decimal(0))
    archived=sum((r['amount_toman'] for r in receipts if r['day']>=CRM_INCOME_CUTOVER.date()),Decimal(0))
    return {'profiles':profiles,'receipts':receipts,'issues':issues,'digest':digest(facts),
        'summary':{'selected_profiles':len(selected),'profiles':dict(Counter(p['action'] for p in profiles.values())),
            'receipts':dict(Counter(r['action'] for r in receipts)),'total_toman':str(candidate_total),
            'source_selected_rows':len(picked),'source_eligible_amount_rows':len(eligible_amounts),
            'source_selected_toman':str(source_total),'held_toman':str(source_total-candidate_total),
            'create_toman':str(create_total),'unchanged_toman':str(unchanged_total),
            'before_cutover_toman':str(before),'archived_from_cutover_toman':str(archived),
            'held_profiles':len(selected-set(profiles)),'held_receipt_rows':len(picked)-len(receipts),'blocked':len(issues),
            'scoped_pos_s_rows':sum(1 for r in receipts if r['scoped_payment_mapping'] and r['method']=='Pos S'),'scoped_cc_g_rows':sum(1 for r in receipts if r['scoped_payment_mapping'] and r['method']=='CC G')}}

@transaction.atomic
def apply_batch(profile_raw,finance_raw,manifest_raw,*,actor,approved=False,expected_digest):
    if not apply_enabled() or approved is not True or not allowed_actor(actor):raise PermissionDenied('فعال‌سازی جداگانه و تأیید صریح مدیر مجاز لازم است.')
    if connection.vendor=='postgresql':
        with connection.cursor() as cursor:
            if not connection.savepoint_ids:cursor.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext('greenlife-farsicom-purchases')::bigint)")
    selected,_,_,_,_,_=validate_manifest(manifest_raw,profile_raw,finance_raw)
    source_rows,_=_profile_rows(profile_raw,selected)
    lock_numbers([r.phone for r in source_rows])
    plan=preview_batch(profile_raw,finance_raw,manifest_raw)
    if plan['issues'] or plan['digest']!=expected_digest:
        raise ValueError('مغایرت یا تغییر پیش‌نمایش؛ هیچ ثبتی انجام نشد.')
    made=filled=receipts=0
    for p in plan['profiles'].values():
        if p['action']=='create':
            patient=PatientProfile.objects.create(created_by=actor,**p['changes']);made+=1
        elif p['action']=='fill':
            patient=p['patient']
            if PatientProfile.objects.filter(pk=patient.pk,updated_at=patient.updated_at).update(**p['changes'],updated_at=timezone.now())!=1:
                raise ValueError('پرونده هم‌زمان تغییر کرد.')
            filled+=1
        else:continue
        AuditLog.objects.create(actor=actor,action='farsicom_batch_profile',object_type='PatientProfile',object_id=str(patient.pk),
            method='POST',path='/admin/core/patientprofile/farsicom/approved-batch/',metadata={'batch':expected_digest,'fields':sorted(p['changes'])})
    for r in plan['receipts']:
        if r['action']!='create':continue
        mapping_metadata={'migration_payment_method_mapping':r['scoped_payment_mapping'],'migration_payment_method_applied':r['method']} if r['scoped_payment_mapping'] else {}
        tx=FinancialTransaction.objects.create(source='crm',external_id=r['external_id'],entry_type='inc',branch=r['branch'],
          occurred_at=datetime.combine(r['day'],time.min,tzinfo=TEHRAN),amount=r['amount_rial'],payment_method=r['method'],
          person_name=r['person_name'],patient_ref=r['row'].code,
          service=r['service'],sale_reason=r['sale_reason'],review_status='approved',reviewed_by=actor,reviewed_at=timezone.now(),
          description='انتقال تاریخی بررسی‌شده فارسیکام، بدون فیش ساختگی',
          raw_data={**r['source'],'migration_source_id':r['external_id'],'source_amount_unit':'TOMAN',
                    'source_receipt_row':r['number'],'source_evidence_ref':r['evidence_ref'],'batch_digest':expected_digest,**mapping_metadata})
        receipts+=1
        AuditLog.objects.create(actor=actor,action='farsicom_batch_receipt',object_type='FinancialTransaction',object_id=str(tx.pk),
            method='POST',path='/admin/core/patientprofile/farsicom/approved-batch/',metadata={'batch':expected_digest,'row':r['number'],**({'historical_payment_mapping_rule':r['scoped_payment_mapping']['rule']} if r['scoped_payment_mapping'] else {})})
    from .crm_income_archive import CRM_INCOME_CUTOVER
    newly=[r for r in plan['receipts'] if r['action']=='create']
    return {'profiles_created':made,'profiles_filled':filled,'receipts_created':receipts,
            'receipts_unchanged':sum(r['action']=='unchanged' for r in plan['receipts']),
            'source_selected_toman':plan['summary']['source_selected_toman'],
            'receipt_created_toman':plan['summary']['create_toman'],
            'receipt_unchanged_toman':plan['summary']['unchanged_toman'],
            'historical_created_toman':str(sum((r['amount_toman'] for r in newly if r['day']<CRM_INCOME_CUTOVER.date()),Decimal(0))),
            'archived_created_toman':str(sum((r['amount_toman'] for r in newly if r['day']>=CRM_INCOME_CUTOVER.date()),Decimal(0)))}
