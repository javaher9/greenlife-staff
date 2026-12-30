from datetime import datetime, time
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Avg, Count, Min, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from .crm_income_archive import is_archived_income
from .patient_receipt_totals import FIELDS as RECEIPT_FIELDS, patient_receipt_totals
from .models import (
    BodyAnalysisRecord, ConsultationPlan, ConsultationPlanItem, DeviceSessionBooking, FinancialTransaction,
    PatientCareNote, PatientDeviceProgram, PatientDietProgram, PatientLipolyticProgram,
    PatientProfile, PatientTeamRating, ReferralLead, SmsMessageLog, Task, VisitAppointment,
    lead_phone_variants, normalize_lead_phone,
)
from .consultation_deposits import appointment_deposits, deposit_summary
from .reception_patient import ensure_patient_for_contact
from .sms import SmsGatewayError, send_sms
from .staff_dates import format_staff_date
from intake.models import IntakeInvitation
from .intake_summary import compact_medical_summary
from .me_diet_models import MeMealReport
from .independent_treatment_models import IndependentTreatmentRequest
from .scan_analysis_display import scan_summary, scan_history_rows
from .patient_360_search import can_search_patient_360


ALLOWED_ROLES={'admin','internal_manager','manager','doctor','consultant','receptionist','call_center'}


def _profile(request):
    profile=getattr(request.user,'profile',None)
    if not profile or profile.role not in ALLOWED_ROLES:
        raise PermissionDenied('دسترسی به پرونده ۳۶۰ بیمار برای این نقش فعال نیست.')
    return profile


def _can_view_full_phone(request, profile):
    return bool(request.user.is_superuser or profile.role in {'admin','internal_manager'})


def _assert_patient_access(request, patient, profile):
    if patient.farsicom_status == 'won' and not patient.home_branch_id:
        if not (request.user.is_superuser or profile.role in {'admin', 'internal_manager'}):
            raise PermissionDenied('شعبه پرونده واردشده هنوز تأیید نشده است.')
    variants=lead_phone_variants(patient.phone)
    if profile.role=='call_center':
        allowed=ReferralLead.objects.filter(phone__in=variants).filter(
            Q(assigned_to=profile) | Q(first_appointment_by=request.user) | Q(created_by=request.user)
        ).exists()
        if not allowed:
            raise PermissionDenied('این پرونده در چرخه کاری شما قرار ندارد.')
        return
    if profile.role in {'manager','doctor','consultant','receptionist'} and profile.branch_id:
        if patient.home_branch_id and patient.home_branch_id!=profile.branch_id:
            if not VisitAppointment.objects.filter(
                branch_id=profile.branch_id,phone__in=variants,
            ).exists():
                raise PermissionDenied('این پرونده برای شعبه شما قابل مشاهده نیست.')


def _masked_phone(value):
    digits=''.join(ch for ch in str(value or '') if ch.isdigit())
    if not digits:
        return '—'
    if len(digits)<=7:
        return '***'
    return f'{digits[:4]}***{digits[-4:]}'


def _age(birth_date):
    if not birth_date:
        return None
    today=timezone.localdate()
    return today.year-birth_date.year-((today.month,today.day)<(birth_date.month,birth_date.day))


def _phone_matched_profiles(phone):
    variants=lead_phone_variants(phone)
    return list(PatientProfile.objects.filter(phone__in=variants).select_related('home_branch').order_by('id'))


def _hydrate_from_siblings(patient, siblings):
    """Fill only blank stable demographics from same-mobile records; never overwrite."""
    fields=('birth_date','sex','height_cm','neighborhood','address_summary','medical_history','crm_id')
    changed=[]
    for field in fields:
        if getattr(patient,field):
            continue
        value=next((getattr(item,field) for item in siblings if getattr(item,field)
                    and (field != 'crm_id' or item.farsicom_status != 'won')),None)
        if value:
            setattr(patient,field,value)
            changed.append(field)
    if not patient.is_vip and any(item.is_vip for item in siblings):
        patient.is_vip=True
        changed.append('is_vip')
    if changed:
        changed.append('updated_at')
        patient.save(update_fields=changed)


def _patient_from_appointment(appointment, user):
    phone=normalize_lead_phone(appointment.phone)
    if not phone:
        return None
    matches=_phone_matched_profiles(phone)
    patient=next((item for item in matches if normalize_lead_phone(item.phone)==phone),None)
    if not patient:
        patient=PatientProfile.objects.create(
            phone=phone,
            full_name=appointment.full_name,
            home_branch=appointment.branch,
            created_by=user,
        )
        matches=[patient]
    changed=[]
    if appointment.full_name and patient.full_name!=appointment.full_name:
        patient.full_name=appointment.full_name
        changed.append('full_name')
    if not patient.home_branch_id and appointment.branch_id:
        patient.home_branch=appointment.branch
        changed.append('home_branch')
    if patient.phone!=phone and not PatientProfile.objects.filter(phone=phone).exclude(pk=patient.pk).exists():
        patient.phone=phone
        changed.append('phone')
    if changed:
        changed.append('updated_at')
        patient.save(update_fields=changed)
    _hydrate_from_siblings(patient,matches)
    return patient


def _join_text(parts):
    clean=[]
    for value in parts:
        value=(value or '').strip()
        if value and value not in clean:
            clean.append(value)
    return ' • '.join(clean)


@login_required
def patient_360_quick_from_appointment(request, appointment_id):
    """Compact patient profile for the appointment calendar without leaving the page."""
    profile=_profile(request)
    appointment=get_object_or_404(
        VisitAppointment.objects.select_related(
            'branch','lead','lead__assigned_to','lead__first_appointment_by','lead__created_by','created_by'
        ),
        pk=appointment_id,
    )

    # Keep the exact Patient 360 access boundaries; the popup must never widen access.
    if profile.role in {'manager','doctor','consultant','receptionist'} and profile.branch_id:
        if appointment.branch_id!=profile.branch_id:
            raise PermissionDenied('این بیمار متعلق به شعبه شما نیست.')
    if profile.role=='call_center':
        lead=appointment.lead
        allowed=bool(
            appointment.created_by_id==request.user.id
            or (
                lead and (
                    lead.assigned_to_id==profile.id
                    or lead.first_appointment_by_id==request.user.id
                    or lead.created_by_id==request.user.id
                )
            )
        )
        if not allowed:
            raise PermissionDenied('این پرونده در چرخه کاری شما قرار ندارد.')

    patient=_patient_from_appointment(appointment,request.user)
    if not patient:
        return JsonResponse({'ok':False,'error':'شماره موبایل معتبر برای این پرونده وجود ندارد.'},status=400)
    _assert_patient_access(request,patient,profile)

    variants=lead_phone_variants(patient.phone)
    siblings=_phone_matched_profiles(patient.phone)
    sibling_ids=[item.pk for item in siblings] or [patient.pk]

    appointment_qs=(
        VisitAppointment.objects.filter(phone__in=variants)
        .select_related('branch__country','created_by')
        .order_by('-appointment_date','-appointment_time','-id')
    )
    appointment_ids=list(appointment_qs.values_list('id',flat=True)[:120])
    recent_appointments=list(appointment_qs[:3])

    rating_stats=PatientTeamRating.objects.filter(patient_id__in=sibling_ids).aggregate(
        overall=Avg('overall_score'),
    )
    latest_staff_note=(
        PatientCareNote.objects.filter(patient_id__in=sibling_ids,note_type='staff')
        .select_related('author').order_by('-created_at','-id').first()
    )
    latest_lead=(
        ReferralLead.objects.filter(phone__in=variants)
        .select_related('assigned_to__user').order_by('-updated_at','-id').first()
    )
    payment_qs=FinancialTransaction.objects.filter(entry_type='inc',review_status='approved').filter(
        Q(appointment_id__in=appointment_ids)
        | (Q(appointment__isnull=True) & (Q(patient_ref__in=variants)
            | (Q(patient_ref=patient.crm_id) if patient.crm_id else Q(pk__in=[]))))
    )
    payment_summary=patient_receipt_totals(payment_qs.values(*RECEIPT_FIELDS))
    latest_payment=payment_qs.filter(pk__in=payment_summary['confirmed_ids']).select_related('branch__country').order_by('-occurred_at','-id').first()
    approved_total=payment_summary['approved']
    latest_plan=(
        ConsultationPlan.objects.filter(appointment_id__in=appointment_ids)
        .select_related('appointment').order_by('-updated_at','-id').first()
    )

    if profile.role=='call_center' or _can_view_full_phone(request,profile):
        phone_display=patient.phone
    else:
        phone_display=_masked_phone(patient.phone)

    def appt_row(item):
        return {
            'date':format_staff_date(item.appointment_date,item.branch.country if item.branch_id else None),
            'time':item.appointment_time.strftime('%H:%M'),
            'branch':item.branch.name if item.branch_id else '—',
            'status':item.get_status_display(),
            'service':item.service or '',
        }

    last_call=''
    if latest_lead:
        last_call=latest_lead.get_contact_result_display() if latest_lead.contact_result else latest_lead.get_status_display()

    payload={
        'ok':True,
        'patient':{
            'id':patient.pk,
            'name':patient.full_name,
            'phone':phone_display,
            'branch':patient.home_branch.name if patient.home_branch_id else appointment.branch.name,
            'is_vip':patient.is_vip,
            'appointment_count':appointment_qs.count(),
            'rating':round(float(rating_stats['overall']),1) if rating_stats['overall'] is not None else None,
            'approved_total':str(approved_total),
            'crm_archive_unmatched':str(payment_summary['crm_archive_unmatched']),
            'historical_gross_approved':str(payment_summary['historical_gross_approved']),
            'last_call':last_call or '—',
            'latest_note':latest_staff_note.body[:260] if latest_staff_note else '',
            'latest_payment':{
                'amount':str(latest_payment.amount),
                'date':format_staff_date(latest_payment.occurred_at,latest_payment.branch.country if latest_payment.branch_id else None),
            } if latest_payment else None,
            'package':{
                'status':latest_plan.get_status_display(),
                'amount':str(latest_plan.final_amount_toman or 0),
            } if latest_plan else None,
            'recent_appointments':[appt_row(item) for item in recent_appointments],
            'full_profile_url':reverse('patient_360',args=[patient.pk]),
        },
    }
    response=JsonResponse(payload,json_dumps_params={'ensure_ascii':False})
    response['Cache-Control']='no-store, private'
    return response


@login_required
def patient_360_from_appointment(request, appointment_id):
    profile=_profile(request)
    appointment=get_object_or_404(
        VisitAppointment.objects.select_related('branch'),
        pk=appointment_id,
    )
    if profile.role in {'manager','doctor','consultant','receptionist'} and profile.branch_id:
        if appointment.branch_id!=profile.branch_id:
            raise PermissionDenied('این بیمار متعلق به شعبه شما نیست.')
    patient=_patient_from_appointment(appointment,request.user)
    if not patient:
        messages.error(request,'شماره موبایل معتبر برای ساخت پرونده بیمار وجود ندارد.')
        return redirect('dashboard')
    return redirect('patient_360',pk=patient.pk)


@login_required
def patient_360(request, pk):
    profile=_profile(request)
    patient=get_object_or_404(
        PatientProfile.objects.select_related('home_branch__country','created_by'),
        pk=pk,
    )
    variants=lead_phone_variants(patient.phone)
    siblings=_phone_matched_profiles(patient.phone)
    sibling_ids=[item.pk for item in siblings] or [patient.pk]
    _assert_patient_access(request,patient,profile)
    _hydrate_from_siblings(patient,siblings)

    appointment_qs=(
        VisitAppointment.objects
        .filter(phone__in=variants)
        .select_related('branch__country','doctor_completed_by','created_by','lead')
        .order_by('-appointment_date','-appointment_time','-id')
    )
    appointments=list(appointment_qs[:100])
    appointment_ids=[item.pk for item in appointments]

    credit_receipts = appointment_deposits(
        appointment_qs.order_by().values('pk'),
        patient_ids=sibling_ids if profile.role in {'admin', 'internal_manager', 'call_center'} else (),
    )
    if profile.role == 'call_center':
        credit_receipts = credit_receipts.filter(call_center_owner=request.user)
    elif profile.role not in {'admin', 'internal_manager'} and profile.branch_id:
        credit_receipts = credit_receipts.filter(appointment__branch_id=profile.branch_id)
    held_receipts = credit_receipts.filter(appointment__isnull=True).order_by().values('pk')
    finance_qs=(
        FinancialTransaction.objects
        .filter(entry_type='inc')
        .filter(
            Q(appointment_id__in=appointment_ids)
            | Q(pk__in=held_receipts)
            | (Q(appointment__isnull=True) & (Q(patient_ref__in=variants)
                | (Q(patient_ref=patient.crm_id) if patient.crm_id else Q(pk__in=[]))))
        )
        .exclude(review_status='cancelled')
        .select_related('branch__country','appointment','recorded_by')
        .order_by('-occurred_at','-id')
    )
    deposit_credit = deposit_summary(credit_receipts)
    payment_summary=patient_receipt_totals(finance_qs.values(*RECEIPT_FIELDS))
    approved_paid=payment_summary['approved']
    pending_paid=payment_summary['pending']

    leads=list(
        ReferralLead.objects.filter(phone__in=variants)
        .select_related('assigned_to__user','first_appointment_by','referrer')
        .order_by('-created_at')[:40]
    )
    sms=list(
        SmsMessageLog.objects.filter(Q(number__in=variants)|Q(appointment_id__in=appointment_ids))
        .select_related('appointment','created_by')
        .order_by('-created_at')[:50]
    )
    analyses=list(
        BodyAnalysisRecord.objects.filter(patient_id__in=sibling_ids)
        .select_related('recorded_by').order_by('-recorded_at','-id')[:48]
    )
    latest_analysis=analyses[0] if analyses else None
    oldest_analysis=analyses[-1] if analyses else None

    diets=list(
        PatientDietProgram.objects.filter(patient_id__in=sibling_ids)
        .select_related('appointment','prescribed_by')
        .order_by('-prescribed_at','-id')[:60]
    )
    devices=list(
        PatientDeviceProgram.objects.filter(patient_id__in=sibling_ids)
        .select_related('appointment','prescribed_by')
        .order_by('-prescribed_at','-id')[:60]
    )
    lipolytics=list(
        PatientLipolyticProgram.objects.filter(patient_id__in=sibling_ids)
        .select_related('appointment','prescribed_by')
        .order_by('-prescribed_at','-id')[:60]
    )
    notes=list(
        PatientCareNote.objects.filter(patient_id__in=sibling_ids)
        .select_related('appointment','author')
        .order_by('-created_at','-id')[:80]
    )
    ratings=list(
        PatientTeamRating.objects.filter(patient_id__in=sibling_ids)
        .select_related('author','author__profile')
        .order_by('-updated_at','-id')[:30]
    )
    rating_stats=PatientTeamRating.objects.filter(patient_id__in=sibling_ids).aggregate(
        overall=Avg('overall_score'),
        cooperation=Avg('cooperation_score'),
        purchase_capacity=Avg('purchase_capacity_score'),
    )
    my_rating=PatientTeamRating.objects.filter(patient=patient,author=request.user).first()
    device_sessions=list(
        DeviceSessionBooking.objects.filter(Q(appointment_id__in=appointment_ids)|Q(patient_id__in=sibling_ids))
        .select_related('device','secondary_device','appointment','plan_item','branch__country')
        .order_by('-starts_at')[:60]
    )
    plan_item_ids={item.plan_item_id for item in device_sessions if item.plan_item_id}
    completed_by_item={
        row['plan_item_id']:row['count']
        for row in DeviceSessionBooking.objects.filter(
            plan_item_id__in=plan_item_ids,status='completed'
        ).values('plan_item_id').annotate(count=Count('id'))
    }
    for session in device_sessions:
        if not session.plan_item_id:
            continue
        total=max(1,int(session.plan_item.quantity or 1))
        completed=min(completed_by_item.get(session.plan_item_id,0),total)
        session.progress_total=total
        session.progress_completed=completed
        session.progress_remaining=max(0,total-completed)
        session.progress_status='completed' if completed>=total else ('active' if completed else 'planned')

    followup_rows=[]
    followup_task_ids=[]
    followup_meta={}
    treatment_items=ConsultationPlanItem.objects.filter(
        plan__appointment_id__in=appointment_ids,kind='device',included=True
    ).select_related('plan__appointment').order_by('-updated_at','-id')
    for item in treatment_items:
        snapshot=dict(item.doctor_snapshot or {})
        task_id=snapshot.get('treatment_followup_task_id')
        if not task_id:
            continue
        try:
            task_id=int(task_id)
        except (TypeError,ValueError):
            continue
        if task_id not in followup_task_ids:
            followup_task_ids.append(task_id)
            followup_meta[task_id]={
                'due':snapshot.get('treatment_followup_due_date'),
                'completed_at':snapshot.get('treatment_completed_at'),
                'appointment':item.plan.appointment,
            }
    tasks={
        item.pk:item for item in Task.objects.filter(pk__in=followup_task_ids)
        .select_related('assigned_to').order_by('-created_at')
    }
    for task_id in followup_task_ids:
        task=tasks.get(task_id)
        if not task:
            continue
        meta=followup_meta.get(task_id,{})
        followup_rows.append({
            'task':task,
            'due':meta.get('due'),
            'completed_at':meta.get('completed_at'),
            'appointment':meta.get('appointment'),
        })

    # Visit matrix: visits are rows; tailored programs are columns.
    diets_by_appt={}
    devices_by_appt={}
    lipolytics_by_appt={}
    notes_by_appt={}
    for item in diets:
        if item.appointment_id:
            diets_by_appt.setdefault(item.appointment_id,[]).append(item)
    for item in devices:
        if item.appointment_id:
            devices_by_appt.setdefault(item.appointment_id,[]).append(item)
    for item in lipolytics:
        if item.appointment_id:
            lipolytics_by_appt.setdefault(item.appointment_id,[]).append(item)
    for item in notes:
        if item.appointment_id:
            notes_by_appt.setdefault(item.appointment_id,[]).append(item)

    visit_rows=[]
    chronological=list(reversed(appointments))
    for number,appt in enumerate(chronological,1):
        appt_diets=diets_by_appt.get(appt.pk,[])
        appt_devices=devices_by_appt.get(appt.pk,[])
        appt_lipos=lipolytics_by_appt.get(appt.pk,[])
        appt_notes=notes_by_appt.get(appt.pk,[])
        food=_join_text([item.diet_name for item in appt_diets])
        recommendations=_join_text(
            [item.recommendation_pack for item in appt_diets]
            + [item.note for item in appt_diets if item.note]
            + [item.body for item in appt_notes if item.note_type=='staff']
        )
        prescriptions=_join_text(
            [item.print_template for item in appt_diets if item.print_template]
            + [item.body for item in appt_notes if item.note_type in ('clinical','cem')]
        )
        treatment=_join_text(
            [f'{item.device_name}{(" · "+item.area) if item.area else ""}' for item in appt_devices]
            + [f'{item.protocol_name}{(" · "+item.area) if item.area else ""}' for item in appt_lipos]
        )
        if not any((food,recommendations,prescriptions,treatment)) and not appt.notes:
            continue
        visit_rows.append({
            'number':number,
            'appointment':appt,
            'food':food or '—',
            'recommendations':recommendations or '—',
            'prescriptions':prescriptions or '—',
            'treatment':treatment or '—',
        })

    first_appointment=appointment_qs.aggregate(v=Min('appointment_date'))['v']
    first_lead=ReferralLead.objects.filter(phone__in=variants).aggregate(v=Min('created_at'))['v']
    since_candidates=[item.created_at for item in siblings if item.created_at]
    if first_appointment:
        since_candidates.append(timezone.make_aware(
            datetime.combine(first_appointment,time.min),
            timezone.get_current_timezone(),
        ))
    if first_lead:
        since_candidates.append(first_lead)
    customer_since=min(since_candidates) if since_candidates else patient.created_at

    weight_delta=None
    if latest_analysis and oldest_analysis and latest_analysis.weight_kg is not None and oldest_analysis.weight_kg is not None:
        weight_delta=latest_analysis.weight_kg-oldest_analysis.weight_kg

    recorded_contact_count=ReferralLead.objects.filter(phone__in=variants).filter(
        Q(contact_result__gt='') | ~Q(status='new')
    ).count()

    latest_intake = IntakeInvitation.objects.filter(appointment_id__in=appointment_ids, completed_at__isnull=False).order_by('-completed_at').first()
    medical_intake_summary = compact_medical_summary(latest_intake.answers if latest_intake else {}) if profile.role in {'doctor','admin','internal_manager'} else None
    finance_rows = list(finance_qs[:50])
    for receipt in finance_rows:
        receipt.archived_crm_income = is_archived_income(receipt)
        receipt.duplicate_archive_payment = receipt.pk in payment_summary['duplicate_ids']
        receipt.amount_toman = receipt.amount / 10
    independent_requests=IndependentTreatmentRequest.objects.filter(
        patient_id__in=sibling_ids,
    ).select_related('branch','consultant','medical_reviewed_by','actual_appointment','call_center_owner')
    if not (request.user.is_superuser or profile.role in ('admin','internal_manager')):
        independent_requests=independent_requests.filter(branch_id=profile.branch_id)
    if profile.role=='call_center':
        independent_requests=independent_requests.none()
    context={
        'can_view_lipolytic_sessions': bool(request.user.is_active and profile.is_active and (profile.role in ('admin','internal_manager') or (profile.role in ('consultant','doctor','manager') and profile.branch_id))),
        'independent_requests':list(independent_requests[:40]),
        'can_search_patient_360':can_search_patient_360(request.user, profile),
        'can_create_independent':bool(profile.role=='consultant' and profile.is_active and profile.branch_id
            and (patient.home_branch_id in (None,profile.branch_id)
            or VisitAppointment.objects.filter(branch_id=profile.branch_id,phone__in=variants).exists())),
        'me_meal_reports': MeMealReport.objects.filter(Q(patient_id=patient.pk) | Q(patient__isnull=True, member__phone=patient.phone)).select_related('program').order_by('-day','-updated_at')[:60] if profile.role in {'admin','internal_manager'} or (profile.role in {'doctor','consultant','manager'} and profile.branch_id) else None,
        'medical_intake_summary':medical_intake_summary,
        'complete_weight_intake': latest_intake.answers if latest_intake and latest_intake.answers.get('form_version') == 'weight-loss-v2' and profile.role in {'doctor','admin','internal_manager'} else None,
        'patient':patient,
        'can_view_full_phone':_can_view_full_phone(request,profile),
        'patient_phone_display':patient.phone if _can_view_full_phone(request,profile) else _masked_phone(patient.phone),
        'age':_age(patient.birth_date),
        'customer_since':customer_since,
        'appointments':appointments,
        'appointment_count':appointment_qs.count(),
        'visit_rows':visit_rows,
        'finance_rows':finance_rows,
        'deposit_credit':deposit_credit,
        'approved_paid':approved_paid,
        'crm_archive_unmatched_toman':payment_summary['crm_archive_unmatched']/10,
        'crm_archive_unmatched_pending_toman':payment_summary['crm_archive_unmatched_pending']/10,
        'historical_gross_approved_toman':payment_summary['historical_gross_approved']/10,
        'approved_paid_toman':approved_paid / 10,
        'pending_paid':pending_paid,
        'pending_paid_toman':pending_paid / 10,
        'leads':leads,
        'recorded_contact_count':recorded_contact_count,
        'sms_rows':sms,
        'sms_count':SmsMessageLog.objects.filter(Q(number__in=variants)|Q(appointment_id__in=appointment_ids)).count(),
        'analyses':analyses,
        'latest_analysis':latest_analysis,
        'latest_scan_metrics':scan_summary(latest_analysis),
        'scan_history_rows':scan_history_rows(analyses),
        'weight_delta':weight_delta,
        'diets':diets,
        'devices':devices,
        'lipolytics':lipolytics,
        'notes':notes,
        'ratings':ratings,
        'rating_stats':rating_stats,
        'my_rating':my_rating,
        'can_capture_photo':profile.role in {'receptionist','admin','internal_manager'},
        'can_rate_patient':profile.role in {'call_center','receptionist','consultant','doctor','admin','internal_manager','manager'},
        'device_sessions':device_sessions,
        'followup_rows':followup_rows,
        'linked_profile_count':len(siblings),
        'back_url':request.META.get('HTTP_REFERER') or reverse('dashboard'),
    }
    response=render(request,'core/patient_360.html',context)
    response['Cache-Control']='no-store, private'
    response['Pragma']='no-cache'
    return response


@login_required
def patient_360_followup_complete(request, pk, task_id):
    profile=_profile(request)
    if request.method!='POST':
        return redirect('patient_360',pk=pk)
    patient=get_object_or_404(PatientProfile,pk=pk)
    _assert_patient_access(request,patient,profile)
    variants=lead_phone_variants(patient.phone)
    appointment_ids=list(
        VisitAppointment.objects.filter(phone__in=variants).values_list('id',flat=True)
    )
    item_qs=ConsultationPlanItem.objects.filter(
        plan__appointment_id__in=appointment_ids,kind='device',included=True
    )
    linked=False
    linked_items=[]
    for item in item_qs:
        snapshot=dict(item.doctor_snapshot or {})
        try:
            linked_id=int(snapshot.get('treatment_followup_task_id') or 0)
        except (TypeError,ValueError):
            linked_id=0
        if linked_id==task_id:
            linked=True
            linked_items.append(item)
    if not linked:
        raise PermissionDenied('این پیگیری متعلق به این بیمار نیست.')

    task=get_object_or_404(Task,pk=task_id)
    if not (request.user.is_superuser or profile.role in {'admin','internal_manager','manager'} or task.assigned_to_id==request.user.id):
        raise PermissionDenied('ثبت نتیجه این پیگیری برای شما فعال نیست.')

    result=(request.POST.get('result') or '').strip()[:2500]
    if not result:
        messages.error(request,'نتیجه پیگیری را وارد کنید.')
        return redirect('patient_360',pk=patient.pk)

    task.status='done'
    task.description=(task.description.rstrip()+f'\n\nنتیجه پیگیری: {result}')[:10000]
    task.save(update_fields=['status','description','updated_at'])
    PatientCareNote.objects.create(
        patient=patient,
        appointment=linked_items[0].plan.appointment if linked_items else None,
        author=request.user,
        note_type='staff',
        body=f'نتیجه پیگیری پس از درمان: {result}',
    )
    done_at=timezone.now().isoformat()
    for item in linked_items:
        snapshot=dict(item.doctor_snapshot or {})
        snapshot['treatment_followup_status']='done'
        snapshot['treatment_followup_done_at']=done_at
        snapshot['treatment_followup_result']=result
        item.doctor_snapshot=snapshot
        item.save(update_fields=['doctor_snapshot','updated_at'])
    messages.success(request,'نتیجه پیگیری ثبت و کار بسته شد.')
    return redirect('patient_360',pk=patient.pk)


@login_required
def patient_360_send_sms(request, pk):
    profile=_profile(request)
    if request.method!='POST':
        return redirect('patient_360',pk=pk)
    patient=get_object_or_404(PatientProfile,pk=pk)
    _assert_patient_access(request,patient,profile)
    body=(request.POST.get('body') or '').strip()[:1200]
    if not body:
        messages.error(request,'متن پیامک را وارد کنید.')
        return redirect('patient_360',pk=patient.pk)
    number=normalize_lead_phone(patient.phone)
    try:
        send_sms(number,body,purpose='manual',created_by=request.user)
    except SmsGatewayError as exc:
        messages.error(request,f'ارسال پیامک ناموفق بود: {exc}')
    else:
        messages.success(request,f'پیامک برای {patient.full_name} ارسال شد؛ شماره موبایل نمایش داده نشد.')
    return redirect('patient_360',pk=patient.pk)


@login_required
def patient_360_photo(request, pk):
    profile=_profile(request)
    if profile.role not in {'receptionist','admin','internal_manager'}:
        raise PermissionDenied('ثبت عکس بیمار برای این نقش فعال نیست.')
    patient=get_object_or_404(PatientProfile,pk=pk)
    _assert_patient_access(request,patient,profile)
    if request.method!='POST':
        return redirect('patient_360',pk=patient.pk)
    photo=request.FILES.get('photo')
    if not photo:
        messages.error(request,'عکسی دریافت نشد.')
        return redirect('patient_360',pk=patient.pk)
    if photo.size>5*1024*1024:
        messages.error(request,'حجم عکس باید کمتر از ۵ مگابایت باشد.')
        return redirect('patient_360',pk=patient.pk)
    content_type=(getattr(photo,'content_type','') or '').lower()
    if content_type not in {'image/jpeg','image/png','image/webp'}:
        messages.error(request,'فرمت عکس باید JPG، PNG یا WEBP باشد.')
        return redirect('patient_360',pk=patient.pk)
    patient.photo=photo
    patient.save(update_fields=['photo','updated_at'])
    messages.success(request,'عکس بیمار در پرونده ذخیره شد.')
    return redirect('patient_360',pk=patient.pk)


@login_required
def patient_360_rating(request, pk):
    profile=_profile(request)
    if profile.role not in {'call_center','receptionist','consultant','doctor','admin','internal_manager','manager'}:
        raise PermissionDenied('امتیازدهی بیمار برای این نقش فعال نیست.')
    patient=get_object_or_404(PatientProfile,pk=pk)
    _assert_patient_access(request,patient,profile)
    if request.method!='POST':
        return redirect('patient_360',pk=patient.pk)

    def score(name):
        try:
            value=int(request.POST.get(name) or 3)
        except (TypeError,ValueError):
            value=3
        return max(1,min(5,value))

    rating,_created=PatientTeamRating.objects.update_or_create(
        patient=patient,
        author=request.user,
        defaults={
            'overall_score':score('overall_score'),
            'cooperation_score':score('cooperation_score'),
            'purchase_capacity_score':score('purchase_capacity_score'),
            'tags':(request.POST.get('tags') or '').strip()[:500],
            'note':(request.POST.get('note') or '').strip()[:1200],
        },
    )
    messages.success(request,'ارزیابی شما برای این بیمار ذخیره شد.')
    return redirect('patient_360',pk=patient.pk)


@login_required
def patient_360_from_lead(request, lead_id):
    profile=_profile(request)
    lead=get_object_or_404(ReferralLead.objects.select_related('assigned_to'),pk=lead_id)
    if profile.role=='call_center':
        if not (
            lead.assigned_to_id==profile.pk
            or lead.first_appointment_by_id==request.user.pk
            or lead.created_by_id==request.user.pk
        ):
            raise PermissionDenied('این لید در چرخه کاری شما قرار ندارد.')
    patient=ensure_patient_for_contact(lead.full_name,lead.phone,request.user)
    if patient is None:
        messages.error(request,'این لید شماره موبایل معتبر ندارد.')
        return redirect('call_center_lead',pk=lead.pk)
    return redirect('patient_360',pk=patient.pk)
