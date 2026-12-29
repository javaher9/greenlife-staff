from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from intake.models import intake_status
from .intake_summary import compact_medical_summary
from django.contrib import messages
from django.contrib.messages import get_messages
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import redirect, render
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.urls import reverse
from django.utils import timezone

from .call_center_identity import call_center_display_name
from .patient_ui import attach_patient_photos
from .device_pricing import apply_effective_device_tariff, from_toman_to_million
from .scan_analysis_display import SCAN_FIELDS, scan_value
from .independent_treatment_models import IndependentTreatmentRequest
from .visit_preparation import Readiness, readiness_for, record_waiver
from .models import (
    BodyAnalysisRecord,
    DayaVisitReview,
    InternalMessage,
    PatientCareNote,
    PatientDeviceProgram,
    PatientDietProgram,
    PatientLipolyticProgram,
    PatientProfile,
    ReferralLead,
    StaffNotification,
    TreatmentCatalogItem,
    VisitAppointment,
    VisitPreparation,
    Branch, DeviceBaseTariff, DeviceTypeSchedule, BranchDeviceTypeStatus,
    lead_phone_variants, normalize_lead_phone,
)


DIET_OPTIONS = (
    'رژیم کاهش وزن استاندارد',
    'رژیم کم‌کربوهیدرات',
    'رژیم مدیترانه‌ای',
)
RECOMMENDATION_OPTIONS = (
    'مراجعه اول',
    'یبوست',
    'مصرف آب و فیبر',
    'فعالیت بدنی و سبک زندگی',
)
PRINT_TEMPLATE_OPTIONS = (
    'نسخه استاندارد',
    'نسخه همراه توصیه‌ها',
    'نسخه پیگیری',
)
DEVICE_OPTIONS = (
    'CoolTech Define',
    'Double Define',
    'EM',
    'Super Lift',
)
BODY_AREAS = (
    'شکم و پهلو',
    'ران',
    'ساق',
    'باسن',
    'بازو',
    'سوتین لاین',
    'غبغب',
)


def _catalog_options(category, branch, fallback):
    if category=='device':
        disabled=set(
            BranchDeviceTypeStatus.objects.filter(branch=branch,is_active=False)
            .values_list('device_type_id',flat=True)
        ) if branch else set()
        result=[]
        seen=set()
        base_tariff=DeviceBaseTariff.current()
        for kind in DeviceTypeSchedule.objects.filter(is_active=True).order_by('name','id'):
            key=kind.name.strip().casefold()
            if kind.pk in disabled or key in seen:
                continue
            seen.add(key)
            apply_effective_device_tariff(kind, base_tariff)
            price=f'{kind.price_million} میلیون تومان / {kind.effective_price_unit_display}'
            result.append({'name':kind.name,'price':price})
        return result
    qs=TreatmentCatalogItem.objects.filter(category=category,is_active=True)
    if branch:
        qs=qs.filter(Q(branch__isnull=True)|Q(branch=branch))
    else:
        qs=qs.filter(branch__isnull=True)
    items=list(qs.select_related('branch','rich_content'))
    items.sort(key=lambda item:(
        0 if branch and item.branch_id==branch.id else 1,
        item.sort_order,
        item.name,
    ))
    seen=set()
    result=[]
    for item in items:
        key=item.name.strip().casefold()
        if key in seen:
            continue
        seen.add(key)
        price=''
        if item.price_toman is not None:
            price=from_toman_to_million(item.price_toman)
            if item.unit_label:
                price+=f' / {item.unit_label}'
        detail=getattr(item,'rich_content',None)
        can_preview=bool(detail and detail.is_active)
        result.append({'name':item.name,'price':price,'preview_id':item.pk if can_preview else None})
    if result:
        return result
    return [{'name':name,'price':''} for name in fallback]


def _is_executive_doctor(user):
    return bool(
        getattr(user,'is_superuser',False)
        or (getattr(user,'username','') or '').lower() in settings.EXECUTIVE_USERNAMES
    )


def _doctor_required(view):
    @login_required
    def wrapper(request, *args, **kwargs):
        profile=getattr(request.user,'profile',None)
        if not profile or (profile.role!='doctor' and not _is_executive_doctor(request.user)):
            raise PermissionDenied('این بخش فقط برای پزشک فعال است.')
        return view(request,*args,**kwargs)
    return wrapper


def _age_on(birth_date):
    if not birth_date:
        return None
    today=timezone.localdate()
    return today.year-birth_date.year-((today.month,today.day)<(birth_date.month,birth_date.day))


def _ensure_patient(appointment, doctor):
    """Resolve every repeat visit to the same longitudinal patient by mobile."""
    phone=normalize_lead_phone(appointment.phone)
    if not phone:
        return None
    variants=lead_phone_variants(phone)
    matches=list(
        PatientProfile.objects.filter(phone__in=variants)
        .select_related('home_branch')
        .order_by('id')
    )
    patient=matches[0] if matches else PatientProfile.objects.create(
        phone=phone,
        full_name=appointment.full_name,
        home_branch=appointment.branch,
        created_by=doctor,
    )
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
    stable_fields=('birth_date','sex','height_cm','neighborhood','address_summary','medical_history','crm_id')
    for field in stable_fields:
        if getattr(patient,field):
            continue
        value=next((getattr(item,field) for item in matches if getattr(item,field)
                    and (field != 'crm_id' or item.farsicom_status != 'won')),None)
        if value:
            setattr(patient,field,value)
            changed.append(field)
    if not patient.is_vip and any(item.is_vip for item in matches):
        patient.is_vip=True
        changed.append('is_vip')
    if changed:
        changed.append('updated_at')
        patient.save(update_fields=list(dict.fromkeys(changed)))
    return patient


def _appointment_flower(item):
    if not item or not item.lead_id:
        return ''
    if item.lead.first_appointment_by_id:
        return call_center_display_name(item.lead.first_appointment_by)
    if item.lead.assigned_to_id:
        return call_center_display_name(item.lead.assigned_to)
    return ''


def _appointment_row(item, now):
    if item.status=='cancelled':
        label='لغو شده'; tone='cancelled'
    elif item.care_stage=='consultant':
        label='ارسال به مشاور'; tone='consultant'
    elif item.care_stage=='payment':
        label='در انتظار پرداخت'; tone='payment'
    elif item.care_stage=='closed' or item.status=='completed':
        label='تکمیل شده'; tone='done'
    elif item.status=='arrived':
        state = getattr(item,'visit_readiness',Readiness()).state
        label,tone = {
            'intake_pending': ('در انتظار فرم اولیه','waiting'),
            'scan_pending': ('در انتظار اسکن','waiting'),
            'ready': ('آمادهٔ پزشک','arrived'),
            'waived': ('آمادهٔ پزشک · استثنا ثبت شد','arrived'),
        }.get(state,('در کلینیک','arrived'))
    elif item.status=='booked':
        label='ثبت‌شده · پذیرش نشده'; tone='waiting'
    else:
        local_target=timezone.make_aware(
            datetime.combine(item.appointment_date,item.appointment_time),
            timezone.get_current_timezone(),
        )
        if local_target < now:
            label='زمان گذشته'; tone='late'
        else:
            label='در انتظار'; tone='waiting'
    owner=_appointment_flower(item)
    return {
        'item':item,
        'status_label':label,
        'status_tone':tone,
        'owner':owner,
    }


def _sparkline(values, width=180, height=52):
    values=[float(v) for v in values if v is not None]
    if not values:
        return ''
    if len(values)==1:
        return f'4,{height/2:.1f} {width-4},{height/2:.1f}'
    low=min(values); high=max(values)
    span=high-low or 1
    points=[]
    for index,value in enumerate(values):
        x=4+(width-8)*(index/(len(values)-1))
        y=4+(height-8)*(1-((value-low)/span))
        points.append(f'{x:.1f},{y:.1f}')
    return ' '.join(points)


def _metric_card(analyses, field, label, unit, tone):
    values=[scan_value(item,field) for item in analyses]
    values=[value for value in values if value is not None]
    latest=values[-1] if values else None
    delta=None
    if len(values)>=2:
        try:
            delta=Decimal(latest)-Decimal(values[0])
        except (InvalidOperation,TypeError):
            delta=None
    return {
        'field':field,
        'label':label,
        'unit':unit,
        'tone':tone,
        'latest':latest,
        'delta':delta,
        'points':_sparkline(values),
    }


def _selected_appointment(request, appointments, *, default_appointments=None):
    raw=(request.POST.get('appointment_id') if request.method=='POST' else request.GET.get('appointment')) or ''
    if str(raw).isdigit():
        for item in appointments:
            if item.pk==int(raw):
                return item
    if raw or request.method=='POST':
        # A stale, invalid or out-of-branch explicit appointment must not open
        # another patient's history. Auto-select only when no ID is requested.
        return None
    if default_appointments is not None:
        appointments=default_appointments
    arrived=next((item for item in appointments if item.status=='arrived' and item.care_stage=='doctor'),None)
    waiting=next((item for item in appointments if item.status=='booked'),None)
    return arrived or waiting or (appointments[0] if appointments else None)


def _redirect_to_appointment(appointment_id, branch_id=None):
    url=reverse('doctor_dashboard')
    parts=[]
    if branch_id:
        parts.append(f'branch={branch_id}')
    if appointment_id:
        parts.append(f'appointment={appointment_id}')
    return redirect(url+('?'+'&'.join(parts) if parts else ''))


@_doctor_required
def doctor_dashboard(request):
    profile=request.user.profile
    today=timezone.localdate()
    now=timezone.localtime()
    executive_doctor=_is_executive_doctor(request.user)
    branch_choices=Branch.objects.filter(is_active=True).order_by('name') if executive_doctor else Branch.objects.filter(pk=profile.branch_id)
    requested_branch=(request.POST.get('branch_id') if request.method=='POST' else request.GET.get('branch')) or ''
    branch=None
    if executive_doctor and str(requested_branch).isdigit():
        branch=branch_choices.filter(pk=int(requested_branch)).first()
    if branch is None:
        if profile.branch_id:
            branch=profile.branch
        elif executive_doctor:
            branch=(
                branch_choices.filter(name__icontains='نیاوران').first()
                or branch_choices.filter(name__icontains='نياوران').first()
                or branch_choices.first()
            )
        else:
            branch=branch_choices.first()

    appointment_qs=VisitAppointment.objects.none()
    if branch:
        appointment_qs=(
            VisitAppointment.objects
            .filter(branch=branch,appointment_date=today)
            .exclude(status='cancelled')
            .select_related('lead','lead__assigned_to__user','lead__first_appointment_by','branch')
            .order_by('appointment_time','id')
        )
    # The schedule is visible before check-in, but medical writes remain restricted
    # to the doctor's checked-in queue or visits completed by this doctor.
    appointments=attach_patient_photos(list(appointment_qs))
    clinical_appointments=[
        item for item in appointments
        if (item.status=='arrived' and item.care_stage=='doctor')
        or item.doctor_completed_by_id==request.user.pk
    ]
    readiness_by_id = readiness_for(appointments)
    def waiting_for_preparation(item):
        return (
            item.status == 'arrived' and item.care_stage == 'doctor'
            and not readiness_by_id[item.pk].routine_ready
        )
    for item in appointments:
        item.visit_readiness = readiness_by_id[item.pk]
    selected=_selected_appointment(
        request, clinical_appointments,
        default_appointments=[item for item in clinical_appointments if not waiting_for_preparation(item)],
    )
    selected_readiness = readiness_by_id.get(selected.pk, Readiness()) if selected else Readiness()
    patient=_ensure_patient(selected,request.user) if selected else None

    can_record_daya = bool(
        selected and request.user.is_active and profile.is_active and (
            (selected.status == 'arrived' and selected.care_stage == 'doctor')
            or (selected.status in ('arrived', 'completed') and selected.doctor_completed_by_id == request.user.pk)
        )
    )
    if request.method == 'POST' and request.POST.get('action') == 'daya_review':
        outcome = request.POST.get('outcome')
        if not can_record_daya or outcome not in DayaVisitReview.Outcome.values:
            messages.error(request, 'برای ثبت بررسی دایا، ویزیت مجاز و نتیجه را انتخاب کنید.')
        else:
            review, created = DayaVisitReview.objects.get_or_create(
                appointment=selected, defaults={'outcome': outcome, 'reviewed_by': request.user},
            )
            if created:
                messages.success(request, 'نتیجه بررسی دایا ثبت شد.')
            elif review.outcome != outcome:
                messages.error(request, 'برای این ویزیت قبلاً نتیجه بررسی دایا ثبت شده است.')
        return _redirect_to_appointment(selected.pk if selected else None, branch.pk if branch else None)

    if request.method=='POST':
        if not selected or not patient or selected.status not in ('arrived','completed') or selected.care_stage!='doctor':
            messages.error(request,'ابتدا یکی از بیماران امروز را انتخاب کنید.')
            return _redirect_to_appointment(None,branch.pk if branch else None)

        action=(request.POST.get('action') or '').strip()
        if action=='preparation_waiver':
            try:
                record_waiver(selected, doctor=request.user, reason=request.POST.get('reason'))
            except ValidationError as exc:
                messages.error(request, exc.messages[0])
            else:
                messages.success(request,'استثنای پزشک برای همین ویزیت ثبت شد.')
            return _redirect_to_appointment(selected.pk,branch.pk if branch else None)
        if action=='send_to_consultant':
            selected_id = selected.pk
            with transaction.atomic():
                selected = VisitAppointment.objects.select_for_update().filter(
                    pk=selected_id, branch_id=branch.pk, appointment_date=today,
                    status='arrived', care_stage='doctor',
                ).first()
                if selected is None:
                    messages.error(request,'بیمار باید ابتدا توسط منشی پذیرش شود و در صف پزشک باشد.')
                    return _redirect_to_appointment(None,branch.pk)

                if not readiness_for([selected])[selected.pk].routine_ready:
                    messages.error(request,'برای تکمیل مسیر عادی، فرم اولیه و اسکن همین ویزیت یا استثنای پزشک لازم است.')
                    return _redirect_to_appointment(selected.pk,branch.pk)
                if not (selected.diet_programs.exists() or selected.device_programs.exists() or selected.lipolytic_programs.exists() or selected.care_notes.exists()):
                    messages.error(request,'ابتدا حداقل یک برنامه یا یادداشت پزشکی ثبت کنید.')
                    return _redirect_to_appointment(selected.pk,branch.pk)
                selected.care_stage='consultant'
                selected.doctor_completed_at=timezone.now()
                selected.doctor_completed_by=request.user
                selected.save(update_fields=[
                    'care_stage','doctor_completed_at','doctor_completed_by','updated_at'
                ])

            consultants=User.objects.filter(
                is_active=True,
                profile__is_active=True,
                profile__role='consultant',
                profile__branch=selected.branch,
            )
            doctor_name=request.user.get_full_name() or request.user.username
            plan_bits=[]
            diet_count=selected.diet_programs.count()
            device_count=selected.device_programs.count()
            lipo_count=selected.lipolytic_programs.count()
            if diet_count:
                plan_bits.append(f'{diet_count} برنامه غذایی')
            if device_count:
                plan_bits.append(f'{device_count} برنامه دستگاه')
            if lipo_count:
                plan_bits.append(f'{lipo_count} برنامه لیپولیتیک')
            plan_summary='، '.join(plan_bits) or 'پیشنهاد درمان ثبت‌شده'

            for consultant in consultants:
                StaffNotification.objects.create(
                    user=consultant,
                    title='بیمار جدید در انتظار مشاوره',
                    message=f'{selected.full_name} از طرف {doctor_name} ارسال شد · {plan_summary}',
                    notification_type='doctor_handoff',
                    related_date=timezone.localdate(),
                )

            messages.success(
                request,
                f'ویزیت {selected.full_name} پایان یافت و پرونده برای مشاور ارسال شد.'
            )
            return _redirect_to_appointment(selected.pk,branch.pk if branch else None)

        if action=='diet':
            diet=(request.POST.get('diet_name') or '').strip()
            if not diet:
                messages.error(request,'برنامه غذایی را انتخاب کنید.')
            else:
                PatientDietProgram.objects.create(
                    patient=patient,
                    appointment=selected,
                    diet_name=diet[:160],
                    catalog_item=TreatmentCatalogItem.objects.filter(category='diet',branch__isnull=True,name=diet).first(),
                    recommendation_pack=(request.POST.get('recommendation_pack') or '').strip()[:160],
                    print_template=(request.POST.get('print_template') or '').strip()[:160],
                    note=(request.POST.get('note') or '').strip()[:2000],
                    prescribed_by=request.user,
                )
                messages.success(request,'برنامه غذایی و توصیه‌ها در پرونده ثبت شد.')
            return _redirect_to_appointment(selected.pk,branch.pk if branch else None)

        if action=='device':
            device=(request.POST.get('device_name') or '').strip()
            try:
                sessions=max(1,min(30,int(request.POST.get('sessions') or 1)))
            except (TypeError,ValueError):
                sessions=1
            if not device:
                messages.error(request,'دستگاه را انتخاب کنید.')
            else:
                PatientDeviceProgram.objects.create(
                    patient=patient,
                    appointment=selected,
                    device_name=device[:160],
                    area=(request.POST.get('area') or '').strip()[:120],
                    sessions_prescribed=sessions,
                    note=(request.POST.get('note') or '').strip()[:2000],
                    prescribed_by=request.user,
                )
                messages.success(request,'پیشنهاد دستگاه در پرونده ثبت شد.')
            return _redirect_to_appointment(selected.pk,branch.pk if branch else None)

        if action=='lipolytic':
            protocol=(request.POST.get('protocol_name') or 'لیپولیتیک').strip()
            try:
                sessions=max(1,min(20,int(request.POST.get('sessions') or 1)))
            except (TypeError,ValueError):
                sessions=1
            PatientLipolyticProgram.objects.create(
                patient=patient,
                appointment=selected,
                protocol_name=protocol[:160] or 'لیپولیتیک',
                area=(request.POST.get('area') or '').strip()[:120],
                sessions_prescribed=sessions,
                note=(request.POST.get('note') or '').strip()[:2000],
                prescribed_by=request.user,
            )
            messages.success(request,'برنامه لیپولیتیک در پرونده ثبت شد.')
            return _redirect_to_appointment(selected.pk,branch.pk if branch else None)

        if action=='clinical_note':
            body=(request.POST.get('body') or '').strip()
            if body:
                PatientCareNote.objects.create(
                    patient=patient,appointment=selected,author=request.user,note_type='clinical',body=body[:3000]
                )
                messages.success(request,'یادداشت پزشک ثبت شد.')
            return _redirect_to_appointment(selected.pk,branch.pk if branch else None)

    rows=[_appointment_row(item,now) for item in appointments if not waiting_for_preparation(item)]
    preparation_waiting_rows=[_appointment_row(item,now) for item in appointments if waiting_for_preparation(item)]
    all_today=VisitAppointment.objects.filter(branch=branch,appointment_date=today) if branch else VisitAppointment.objects.none()
    stats={
        'total':all_today.exclude(status='cancelled').count(),
        'arrived':all_today.filter(status='arrived').count(),
        'late':sum(1 for a in all_today.filter(status='booked') if timezone.make_aware(datetime.combine(a.appointment_date,a.appointment_time),timezone.get_current_timezone())<now),
        'cancelled':all_today.filter(status='cancelled').count(),
        'sent':all_today.filter(doctor_completed_by=request.user,care_stage__in=('consultant','payment','closed')).count(),
        'completed':all_today.filter(Q(status='completed')|Q(care_stage='closed')).distinct().count(),
    }

    analyses=[]
    metric_cards=[]
    diet_history=[]
    device_history=[]
    lipolytic_history=[]
    care_notes=[]
    patient_visit_rows=[]
    selected_visit_number=None
    if patient:
        variants=lead_phone_variants(patient.phone)
        sibling_ids=list(PatientProfile.objects.filter(phone__in=variants).values_list('id',flat=True))
        if not sibling_ids:
            sibling_ids=[patient.pk]
        analyses=list(
            BodyAnalysisRecord.objects.filter(patient_id__in=sibling_ids)
            .order_by('-recorded_at','-id')[:36]
        )
        analyses.reverse()
        metric_cards=[
            _metric_card(analyses,field,label,unit,tone)
            for (field,label,unit),tone in zip(
                SCAN_FIELDS,('violet','indigo','green','amber','rose','teal')
            )
        ]

        diet_history=list(
            PatientDietProgram.objects.filter(patient_id__in=sibling_ids)
            .select_related('appointment').order_by('-prescribed_at','-id')[:8]
        )
        device_history=list(
            PatientDeviceProgram.objects.filter(patient_id__in=sibling_ids)
            .select_related('appointment').order_by('-prescribed_at','-id')[:8]
        )
        lipolytic_history=list(
            PatientLipolyticProgram.objects.filter(patient_id__in=sibling_ids)
            .select_related('appointment').order_by('-prescribed_at','-id')[:8]
        )
        care_notes=list(
            PatientCareNote.objects.filter(patient_id__in=sibling_ids)
            .select_related('author','appointment').order_by('-created_at','-id')[:8]
        )

        longitudinal_visits=list(
            VisitAppointment.objects.filter(
                phone__in=variants, status__in=('arrived','completed'),
                appointment_date__lte=today,
            )
            .prefetch_related('diet_programs','device_programs','lipolytic_programs','care_notes')
            .order_by('appointment_date','appointment_time','id')
        )
        for index,item in enumerate(longitudinal_visits,1):
            if selected and item.pk==selected.pk:
                selected_visit_number=index
            diets_for_visit=list(item.diet_programs.all())
            devices_for_visit=list(item.device_programs.all())
            lipos_for_visit=list(item.lipolytic_programs.all())
            notes_for_visit=list(item.care_notes.all())
            patient_visit_rows.append({
                'number':index,
                'appointment':item,
                'diet':'، '.join(x.diet_name for x in diets_for_visit) or '—',
                'recommendations':'، '.join(
                    x.recommendation_pack for x in diets_for_visit if x.recommendation_pack
                ) or '—',
                'prescription':'، '.join(
                    [x.print_template for x in diets_for_visit if x.print_template]
                    + [x.body for x in notes_for_visit if x.note_type=='clinical']
                ) or '—',
                'treatment':'، '.join(
                    [f'{x.device_name}{(" · "+x.area) if x.area else ""}' for x in devices_for_visit]
                    + [f'{x.protocol_name}{(" · "+x.area) if x.area else ""}' for x in lipos_for_visit]
                ) or '—',
            })
        patient_visit_rows=list(reversed(patient_visit_rows[-6:]))

    direct_messages=list(
        InternalMessage.objects.filter(
            Q(sender=request.user,recipient__isnull=False) |
            Q(recipient=request.user)
        )
        .select_related('sender','recipient')
        .order_by('-created_at')[:5]
    )

    patient_summary=None
    if patient:
        patient_summary={
            'name':patient.full_name,
            'age':_age_on(patient.birth_date),
            'height':patient.height_cm,
            'neighborhood':patient.neighborhood,
            'medical_history':patient.medical_history,
            'is_vip':patient.is_vip,
            'photo':patient.photo,
        }

    latest_intake = getattr(selected, 'intake_invitation', None)
    medical_intake_summary = compact_medical_summary(latest_intake.answers) if latest_intake and latest_intake.completed_at else None
    return render(request,'core/doctor/dashboard.html',{
        'medical_intake_summary':medical_intake_summary,
        'doctor_intake_status':intake_status(selected),
        'doctor_profile':profile,
        'doctor_name':request.user.get_full_name() or request.user.username,
        'doctor_branch':branch,
        'pending_independent_treatments':list(
            IndependentTreatmentRequest.objects.filter(
                branch=branch,status='pending_review',
            ).select_related('patient','consultant').order_by('created_at')[:30]
        ) if branch else [],
        'doctor_branch_choices':branch_choices,
        'executive_doctor_mode':executive_doctor,
        'today':today,
        'appointment_rows':rows,
        'preparation_waiting_rows':preparation_waiting_rows,
        'selected_readiness':selected_readiness,
        'can_document_preparation_waiver':bool(
            selected and waiting_for_preparation(selected)
            and request.user.is_active and profile.is_active and profile.role == 'doctor'
            and profile.branch_id == selected.branch_id
        ),
        'preparation_waiver_reasons':VisitPreparation.Waiver.choices,
        'appointment_stats':stats,
        'selected_appointment':selected,
        'daya_review':getattr(selected, 'daya_review', None),
        'can_record_daya':can_record_daya,
        'daya_outcomes':DayaVisitReview.Outcome.choices,
        'selected_flower':_appointment_flower(selected),
        'patient':patient,
        'patient_summary':patient_summary,
        'metric_cards':metric_cards,
        'analysis_count':len(analyses),
        'diet_history':diet_history,
        'device_history':device_history,
        'lipolytic_history':lipolytic_history,
        'care_notes':care_notes,
        'direct_messages':direct_messages,
        'diet_options':_catalog_options('diet',branch,DIET_OPTIONS),
        'recommendation_options':_catalog_options('recommendation',branch,RECOMMENDATION_OPTIONS),
        'print_template_options':_catalog_options('print_template',branch,PRINT_TEMPLATE_OPTIONS),
        'device_options':_catalog_options('device',branch,DEVICE_OPTIONS),
        'lipolytic_options':_catalog_options('lipolytic',branch,('لیپولیتیک',)),
        'body_areas':BODY_AREAS,
        'current_visit_diet_count':selected.diet_programs.count() if selected else 0,
        'current_visit_device_count':selected.device_programs.count() if selected else 0,
        'current_visit_lipolytic_count':selected.lipolytic_programs.count() if selected else 0,
        'current_visit_note_count':selected.care_notes.count() if selected else 0,
        'selected_visit_number':selected_visit_number,
        'patient_visit_rows':patient_visit_rows,
    })


@_doctor_required
@require_POST
def doctor_action_api(request):
    """REST JSON responses for doctor actions, sharing server-side clinical validation."""
    response=doctor_dashboard(request)
    feedback=[{'level':m.level_tag,'text':str(m)} for m in get_messages(request)]
    ok=not any(m['level']=='error' for m in feedback)
    if response.status_code not in (200,302):
        return JsonResponse({'ok':False,'messages':feedback},status=response.status_code)
    return JsonResponse({'ok':ok,'messages':feedback,'redirect':response.get('Location',reverse('doctor_dashboard'))},status=200 if ok else 400)
