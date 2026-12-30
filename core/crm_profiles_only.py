"""Owner-scoped CRM profile-only batch. No receipt, lead, booking or service import.

Private feature flag, explicit actor allowlist and exact reviewed manifest hash
are independent from the normal receipt batch. Source files remain unmodified.
"""
from collections import Counter,defaultdict
from hashlib import sha256
import json,os,re
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import connection,transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from .crm_batch_preview import COLUMNS,MAX_FILE,read_rows,present
from .farsicom_approved_batch import allowed_actor as receipt_actor, digest,_profile_rows,_profile_plan,MANIFEST_LIMIT
from .lead_contacts import lock_numbers
from .models import AuditLog,Branch,PatientProfile

MAX_PROFILES=10
CODE=re.compile(r'[A-Za-z0-9._-]{1,120}\Z')
HEX=re.compile(r'[a-f0-9]{64}\Z')
EVIDENCE=re.compile(r'[A-Za-z0-9._:-]{1,100}\Z')
CLINIC_COLUMNS=('CustomerId','کلینیک','ورودی سرنخ')


def allowed_actor(user):
    cfg=getattr(settings,'CRM_PROFILES_ONLY_USERNAMES',os.getenv('CRM_PROFILES_ONLY_USERNAMES',''))
    return isinstance(cfg,str) and receipt_actor(user) and user.get_username() in {v.strip() for v in cfg.split(',') if v.strip()}


def apply_enabled(manifest_raw):
    flag=getattr(settings,'CRM_PROFILES_ONLY_APPLY_ENABLED',os.getenv('CRM_PROFILES_ONLY_APPLY_ENABLED','0')=='1')
    expected=getattr(settings,'CRM_PROFILES_ONLY_APPROVED_MANIFEST_SHA256',os.getenv('CRM_PROFILES_ONLY_APPROVED_MANIFEST_SHA256',''))
    return flag is True and isinstance(expected,str) and bool(HEX.fullmatch(expected)) and expected==sha256(manifest_raw).hexdigest()


def profile_row_digest(values):
    return digest({k:values[k] for k in COLUMNS})


def validate_manifest(profile_raw,finance_raw,manifest_raw):
    if not all(isinstance(raw,bytes) and 0<len(raw)<=limit for raw,limit in ((profile_raw,MAX_FILE),(finance_raw,MAX_FILE),(manifest_raw,MANIFEST_LIMIT))):
        raise ValueError('دو فایل اصلی و مانیفست محدود لازم است.')
    def no_dupes(pairs):
        out={}
        for k,v in pairs:
            if k in out:raise ValueError('duplicate key')
            out[k]=v
        return out
    try:m=json.loads(manifest_raw,object_pairs_hook=no_dupes)
    except (ValueError,UnicodeError):raise ValueError('مانیفست JSON نامعتبر است.') from None
    keys={'schema','mode','profile_sha256','finance_sha256','owner_approved','approval_ref','profiles'}
    if not isinstance(m,dict) or set(m)!=keys or type(m['schema']) is not int or m['schema']!=1 or m['mode']!='profiles_only' or m['owner_approved'] is not True:
        raise ValueError('فقط مانیفست صریح پرونده بدون هیچ فیش مجاز است.')
    if m['profile_sha256']!=sha256(profile_raw).hexdigest() or m['finance_sha256']!=sha256(finance_raw).hexdigest():
        raise ValueError('اثر انگشت دو فایل اصلی متفاوت است.')
    proof=m['approval_ref']
    if not isinstance(proof,str) or not EVIDENCE.fullmatch(proof):raise ValueError('مرجع تأیید مالک لازم است.')
    selected=m['profiles'];by_id={};by_row=set()
    if not isinstance(selected,list) or not 1<=len(selected)<=MAX_PROFILES:raise ValueError('یک تا ده پرونده دقیق انتخاب شود.')
    for r in selected:
        if not isinstance(r,dict) or set(r)!={'row','crm_id','row_sha256','home_branch','branch_reviewed','identity_reviewed','source_clinic_rows'}:
            raise ValueError('طرح ردیف پرونده یا مرجع شعبه ناقص است.')
        n,code,h,branch,clinic_rows=(r[k] for k in ('row','crm_id','row_sha256','home_branch','source_clinic_rows'))
        if type(n) is not int or n<2 or n>10000 or n in by_row or not isinstance(code,str) or not CODE.fullmatch(code) or code in by_id or not isinstance(h,str) or not HEX.fullmatch(h):
            raise ValueError('سطر، شناسه و هش پرونده باید صریح و یکتا باشد.')
        if not isinstance(branch,str) or not branch.strip() or len(branch)>100 or r['branch_reviewed'] is not True or r['identity_reviewed'] is not True:
            raise ValueError('شعبه و هویت هر پرونده باید جداگانه بررسی شوند.')
        if not isinstance(clinic_rows,list) or not 1<=len(clinic_rows)<=500 or any(type(i) is not int or i<2 or i>10000 for i in clinic_rows) or len(clinic_rows)!=len(set(clinic_rows)):
            raise ValueError('سطرهای مرجع شعبه از فایل مالی لازم‌اند.')
        by_id[code]=r;by_row.add(n)
    return m,by_id


def preview_profiles(profile_raw,finance_raw,manifest_raw):
    m,selected=validate_manifest(profile_raw,finance_raw,manifest_raw)
    # Parse only customer key, clinic and original lead source: no payment ID,
    # amount/method/date, financial plan, posting or sales processing.
    raw_profiles=read_rows(profile_raw,COLUMNS,required_columns=COLUMNS[:-1])
    raw_finance=read_rows(finance_raw,CLINIC_COLUMNS,required_columns=CLINIC_COLUMNS[:2])
    profile_by_row=defaultdict(list)
    for n,v,e in raw_profiles:profile_by_row[n].append((v,e))
    finance_by_code=defaultdict(list)
    issues=[]; valid_ids=set();homes={};origins={}
    for n,v,e in raw_finance:
        code=v['CustomerId']
        # An unassignable customer key could belong to any selected patient;
        # branch proof is incomplete. Ignored payment columns are not parsed.
        if not CODE.fullmatch(code) or any('CustomerId:' in x or 'قالب عددی شناسه' in x for x in e):
            issues.append({'row':n,'reason':'شناسه مشتری در فایل مالی قابل انتساب قطعی نیست.'})
            continue
        if code in selected:finance_by_code[code].append((n,v,e))
    for code,r in selected.items():
        n=r['row'];matches=profile_by_row[n]
        if len(matches)!=1 or matches[0][0]['کد مشتری']!=code or profile_row_digest(matches[0][0])!=r['row_sha256'] or matches[0][1]:
            issues.append({'row':n,'reason':'هش، شناسه یا سطر پرونده اصلی تغییر کرده است.'});continue
        related=finance_by_code[code]
        # Fail closed on missing, inconsistent, or multiple clinics. The
        # reviewed branch must be supported by all source clinic rows, not a
        # guessed CRM prefix, first payment, or phone/name association.
        if (not related or any(e or not present(v['کلینیک']) for _,v,e in related) or len({i for i,_,_ in related})!=len(related)
                or set(r['source_clinic_rows'])!={i for i,_,_ in related} or {v['کلینیک'] for _,v,_ in related}!={r['home_branch']}):
            issues.append({'row':n,'reason':'مرجع کامل شعبه یکتا و بررسی‌شده در فایل مالی تأیید نشد.'});continue
        valid_ids.add(code);homes[code]=r['home_branch']
        origins[code]={v['ورودی سرنخ'] for _,v,_ in related if present(v['ورودی سرنخ'])}
    rows,problems=_profile_rows(profile_raw,valid_ids)
    issues.extend({'row':i['row'],'reason':i['reason']} for i in problems)
    branches=defaultdict(list)
    for b in Branch.objects.filter(is_active=True):branches[b.name].append(b)
    plans,conflicts=_profile_plan(rows,homes,branches) if rows else ({},[])
    issues.extend({'row':i['row'],'reason':i['reason']} for i in conflicts)
    source_status={}
    for code,p in plans.items():
        values=origins[code];existing=p['patient'].farsicom_source if p['patient'] else None
        if len(values)==1 and len(next(iter(values)))<=160:
            value=next(iter(values))
            if not present(existing):
                p['changes']['farsicom_source']=value
                if p['action']=='unchanged':p['action']='fill'
                source_status[code]='preserved'
            elif existing==value:source_status[code]='preserved'
            else:source_status[code]='review'
        else:source_status[code]='review' if values else 'missing'
    if set(plans)!=set(selected) and not issues:issues.append({'row':0,'reason':'همه پرونده‌های انتخابی تأیید نشده‌اند.'})
    facts={'profile_sha256':m['profile_sha256'],'finance_sha256':m['finance_sha256'],'manifest_sha256':sha256(manifest_raw).hexdigest(),
        'profiles':[(code,p['patient'].pk if p['patient'] else None,p['version'],p['action'],p['changes']) for code,p in sorted(plans.items())],
        'issues':issues,'source_status':source_status}
    counts=Counter(p['action'] for p in plans.values())
    safe_rows=[{'row':selected[code]['row'],'status':p['action'],'source_status':source_status[code]} for code,p in plans.items()]
    return {'plans':plans,'issues':issues,'digest':digest(facts),'selected':selected,'approval_ref':m['approval_ref'],
        'profile_sha256':m['profile_sha256'],'finance_sha256':m['finance_sha256'],'rows':safe_rows,
        'summary':{'selected':len(selected),'create':counts['create'],'fill':counts['fill'],'unchanged':counts['unchanged'],'held':len(selected)-len(plans)}}


@sensitive_variables()
@transaction.atomic
def apply_profiles(profile_raw,finance_raw,manifest_raw,*,actor,approved=False,expected_digest,owner_permit=None):
    from .crm_profiles_permits import decode_permit,verify_permit_files,permit_consumed,PERMIT_ACTION
    permit=None
    if approved is not True:raise PermissionDenied
    # PostgreSQL requires isolation selection before any permission/actor query
    # in this transaction. No data write or lock before authorization.
    if connection.vendor=='postgresql' and not connection.savepoint_ids:
        with connection.cursor() as c:c.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
    if owner_permit is not None:
        # Do not rely on a permission cache populated at preview time.
        from django.contrib.auth import get_user_model
        User=get_user_model()
        if not actor or not actor.is_authenticated:raise PermissionDenied
        try:actor=User.objects.get(pk=actor.pk)
        except User.DoesNotExist:raise PermissionDenied from None
        permit=verify_permit_files(decode_permit(owner_permit,actor),(profile_raw,finance_raw,manifest_raw))
    elif not allowed_actor(actor) or not apply_enabled(manifest_raw):
        raise PermissionDenied('فعال‌سازی جداگانه و تأیید صریح همان مانیفست لازم است.')
    if connection.vendor=='postgresql':
        with connection.cursor() as c:
            c.execute("SELECT pg_advisory_xact_lock(hashtext('greenlife-farsicom-purchases')::bigint)")
    # The existing PostgreSQL transaction-level advisory lock serializes all
    # approved CRM operations. Check consumption only under that lock; marking
    # consumption below is atomic with profile/audit writes and rolls back on
    # any stale digest, identity conflict or error. No durable enable flag.
    if permit is not None:
        # A long wait for the lock must not extend permit lifetime.
        if decode_permit(owner_permit,actor)!=permit or permit_consumed(permit):raise PermissionDenied('این مجوز قبلاً مصرف شده یا معتبر نیست.')
    _,selected=validate_manifest(profile_raw,finance_raw,manifest_raw)
    source_rows,_=_profile_rows(profile_raw,set(selected));lock_numbers([r.phone for r in source_rows])
    plan=preview_profiles(profile_raw,finance_raw,manifest_raw)
    if plan['issues'] or plan['digest']!=expected_digest:
        raise ValueError('مغایرت یا تغییر پیش‌نمایش؛ هیچ ثبتی انجام نشد.')
    created=filled=unchanged=0
    for code,p in plan['plans'].items():
        if p['action']=='create':
            patient=PatientProfile.objects.create(created_by=actor,**p['changes']);created+=1
        elif p['action']=='fill':
            patient=p['patient']
            if PatientProfile.objects.filter(pk=patient.pk,updated_at=patient.updated_at).update(**p['changes'],updated_at=timezone.now())!=1:
                raise ValueError('پرونده هم‌زمان تغییر کرد.')
            filled+=1
        elif p['action']=='unchanged':unchanged+=1;continue
        else:raise ValueError('عملیات پرونده نامعتبر است.')
        # No raw patient detail in general audit. Immutable owner-retained
        # original pair+row hashes, row index and explicit evidence reference.
        AuditLog.objects.create(actor=actor,action='farsicom_profiles_only',object_type='PatientProfile',object_id=str(patient.pk),method='POST',
            path='/admin/core/patientprofile/farsicom/profiles-only/',metadata={'batch':expected_digest,'profile_sha256':plan['profile_sha256'],
            'finance_sha256':plan['finance_sha256'],'source_row':selected[code]['row'],'source_row_sha256':selected[code]['row_sha256'],
            'approval_ref':plan['approval_ref'],'fields':sorted(p['changes'])})
    if permit is not None:
        AuditLog.objects.create(actor=actor,action=PERMIT_ACTION,object_type='CRMProfilesPermit',object_id=permit['nonce'],method='POST',
            path='/admin/core/patientprofile/farsicom/profiles-only/',metadata={'manifest_sha256':permit['manifest_sha256'],
              'profile_sha256':permit['profile_sha256'],'finance_sha256':permit['finance_sha256'],'approval_ref':permit['approval_ref'],
              'batch':expected_digest,'created':created,'filled':filled,'unchanged':unchanged})
    return {'profiles_created':created,'profiles_filled':filled,'profiles_unchanged':unchanged,'receipts_created':0}
