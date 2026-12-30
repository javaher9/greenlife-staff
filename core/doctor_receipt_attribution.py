"""Clinical attribution and management own-patient recognition are distinct."""
import hashlib,json,re
from datetime import timezone as dt_timezone
from decimal import Decimal
from django.db.models import prefetch_related_objects
from django.contrib.auth.models import User
from .models import DoctorAttributionDecision, PatientProfile, normalize_lead_phone, lead_phone_variants
from .crm_income_archive import CRM_INCOME_CUTOVER,is_archived_income
from .flower_attribution_views import is_approver,is_consultant

def canonical_phone(value):
    if not re.fullmatch(r'[+0-9۰-۹٠-٩ ()-]+',str(value or '').strip()):return ''
    phone=normalize_lead_phone(value)
    return phone if len(phone)==11 and phone.startswith('09') and phone.isascii() and phone.isdigit() else ''

def patient_identity(receipt):
    """Only explicit appointment or uniquely matched stored CRM/phone identity."""
    a=receipt.appointment if receipt.appointment_id else None
    ref=(receipt.patient_ref or '').strip()
    if a:
        phone=canonical_phone(a.phone)
        if not phone or a.branch_id!=receipt.branch_id:return '', 'تعارض هویت یا شعبه نوبت'
        if ref and canonical_phone(ref)!=phone:
            matches=list(PatientProfile.objects.filter(crm_id=ref).values_list('phone',flat=True)[:2])
            if len(matches)!=1 or canonical_phone(matches[0])!=phone:return '', 'تعارض شناسه بیمار با نوبت'
        return phone,''
    if canonical_phone(ref):return canonical_phone(ref),''
    if ref:
        matches=list(PatientProfile.objects.filter(crm_id=ref).values_list('phone',flat=True)[:2])
        if len(matches)==1 and canonical_phone(matches[0]):return canonical_phone(matches[0]),''
    return '', 'هویت بیمار در سند کامل نیست'

def clinical_doctor(receipt):
    phone,problem=patient_identity(receipt)
    if not phone:return None,problem
    if not receipt.appointment_id:return None,'نوبت پزشکی به دریافت متصل نیست'
    a=receipt.appointment
    if a.status not in ('arrived','completed') or a.care_stage not in ('consultant','payment','closed'):
        return None,'چرخه ویزیت تکمیل نشده'
    if not a.doctor_completed_by_id or not a.doctor_completed_at or a.doctor_completed_at>receipt.occurred_at:
        return None,'پزشک یا زمان تکمیل ویزیت مستند نیست'
    doctor=a.doctor_completed_by
    if getattr(getattr(doctor,'profile',None),'role',None)!='doctor':
        return None,'نقش تکمیل‌کننده ویزیت پزشک نیست'
    # Completion evidence only proves treating doctor, never own-patient referral.
    return doctor,'پزشک ویزیت مستند'

def _workflow_scope(receipt):
    data=receipt.raw_data if isinstance(receipt.raw_data,dict) else {}
    return bool(receipt.branch_id and receipt.branch.country_id and receipt.branch.country.code=='IR'
      and receipt.occurred_at>=CRM_INCOME_CUTOVER and not is_archived_income(receipt)
      and receipt.source in ('manual','sheet') and receipt.entry_type=='inc' and receipt.amount>0
      and receipt.review_status in ('approved','pending') and receipt.sale_reason!='skin_care'
      and data.get('payment_kind')!='call_center_deposit')

def workflow_allowed(receipt):
    # The original ownership/commission gate remains strictly identity-bound.
    return _workflow_scope(receipt) and bool(patient_identity(receipt)[0])

def manual_doctor_only_allowed(receipt):
    # Missing identity is not a contrary identity. Never override a linked
    # appointment conflict or use a manual doctor's name as identity evidence.
    return (_workflow_scope(receipt) and not receipt.appointment_id
            and not patient_identity(receipt)[0])

def attribution_edit_allowed(receipt):
    return workflow_allowed(receipt) or manual_doctor_only_allowed(receipt)

def doctor_choices(receipt):
    return User.objects.filter(is_active=True,profile__is_active=True,profile__role='doctor',
                 profile__branch_id=receipt.branch_id).order_by('first_name','last_name','pk')

INLINE_NAME_EVIDENCE = "انتخاب دستی نام پزشک؛ بدون تأیید بیمار اختصاصی یا پورسانت"

def snapshot(receipt):
    a=receipt.appointment if receipt.appointment_id else None
    # Deliberately independent of flower assignment or sales/creator identity.
    values=[receipt.pk,format(Decimal(receipt.amount).normalize(),'f'),receipt.branch_id,receipt.appointment_id,
       receipt.occurred_at.astimezone(dt_timezone.utc).isoformat(),receipt.source,receipt.entry_type,
       'approved' if receipt.review_status in ('approved','pending') else receipt.review_status,
       receipt.sale_reason,receipt.sale_origin,receipt.patient_ref,receipt.tracking_number,
       receipt.payment_method,str(receipt.receipt_image or ''),receipt.external_id,
       patient_identity(receipt)[0]]
    if a:values.extend([a.branch_id,a.phone,a.status,a.care_stage,a.doctor_completed_by_id,
                  a.doctor_completed_at.astimezone(dt_timezone.utc).isoformat() if a.doctor_completed_at else None])
    return hashlib.sha256(json.dumps(values,ensure_ascii=False).encode()).hexdigest()

def version(receipt,decision):
    return hashlib.sha256((snapshot(receipt)+':'+(decision.updated_at.isoformat() if decision else '-')).encode()).hexdigest()

def decision_valid(receipt,decision):
    return bool(decision and decision.status=='approved' and decision.reviewed_by_id and decision.reviewed_at
      and receipt.review_status=='approved' and workflow_allowed(receipt)
      and decision.receipt_snapshot==snapshot(receipt)
      and getattr(getattr(decision.doctor,'profile',None),'role',None)=='doctor')

def manual_doctor_decision_valid(receipt,decision):
    return bool(decision and decision.status=='approved' and decision.reviewed_by_id and decision.reviewed_at
      and receipt.review_status=='approved' and manual_doctor_only_allowed(receipt)
      and not decision.own_patient and decision.receipt_snapshot==snapshot(receipt)
      and doctor_choices(receipt).filter(pk=decision.doctor_id).exists())

def pending_doctor_decision_valid(receipt,decision):
    # A proposal is not current evidence after any receipt/identity change,
    # after archival, or when the proposed physician is no longer eligible.
    return bool(decision and decision.status=='pending' and workflow_allowed(receipt)
      and decision.receipt_snapshot==snapshot(receipt)
      and doctor_choices(receipt).filter(pk=decision.doctor_id).exists())

def own_patient_candidate(receipt,decision):
    """Candidate fact for explicit payroll reviewer only; never triggers payment."""
    return bool(decision_valid(receipt,decision) and decision.own_patient)

def annotate_doctor_rows(entries,actor):
    entries=list(entries)
    prefetch_related_objects(entries,'branch__country','appointment__doctor_completed_by__profile')
    decisions={x.receipt_id:x for x in DoctorAttributionDecision.objects.filter(receipt_id__in=[r.pk for r in entries]).select_related('doctor__profile')}
    approver=is_approver(actor)
    branch_options={}
    for r in entries:
        treating,clinical_state=clinical_doctor(r)
        r.doctor_treating=treating
        r.doctor_clinical_state=clinical_state
        r.doctor_decision=decisions.get(r.pk)
        r.doctor_decision_valid=decision_valid(r,r.doctor_decision)
        r.doctor_pending_valid=pending_doctor_decision_valid(r,r.doctor_decision)
        r.doctor_own_candidate=own_patient_candidate(r,r.doctor_decision)
        r.doctor_manual_only=manual_doctor_only_allowed(r)
        r.doctor_manual_valid=manual_doctor_decision_valid(r,r.doctor_decision)
        r.doctor_manual_pending=bool(r.doctor_manual_only and r.doctor_decision
              and r.doctor_decision.status=='pending' and not r.doctor_decision.own_patient
              and r.doctor_decision.receipt_snapshot==snapshot(r)
              and doctor_choices(r).filter(pk=r.doctor_decision.doctor_id).exists())
        r.doctor_can_edit=attribution_edit_allowed(r) and (approver or (is_consultant(actor,r) and
              (r.doctor_decision is None or r.doctor_decision.status in ('pending','rejected'))))
        r.doctor_can_review=approver
        r.doctor_inline_version=version(r,r.doctor_decision) if r.doctor_can_edit else ''
        if r.doctor_can_edit and r.branch_id not in branch_options:
            branch_options[r.branch_id]=list(doctor_choices(r).values_list('id','first_name','last_name','username'))
        r.doctor_inline_options=branch_options.get(r.branch_id,[]) if r.doctor_can_edit else []
        r.doctor_inline_selected=r.doctor_decision.doctor_id if r.doctor_decision else (treating.pk if treating else None)
        r.doctor_inline_name_only=not r.doctor_decision or r.doctor_decision.evidence==INLINE_NAME_EVIDENCE or r.doctor_decision.status=='rejected'
        r.doctor_archived=is_archived_income(r)
    return entries
