"""Out-of-cycle proposal, physician approval and actual booked visit hand-off.

No placeholder VisitAppointment, no automatic clinical attestation, no payment
record, and no fabricated performed treatment are created by this workflow.
"""
from datetime import date, datetime
from decimal import Decimal
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .device_pricing import device_unit_price, to_toman_from_million
from .doctor_views import _catalog_options, BODY_AREAS, DEVICE_OPTIONS, _is_executive_doctor
from .models import (
    Branch, ConsultationPlan, ConsultationPlanItem, EmployeeProfile,
    FinancialTransaction, IndependentTreatmentRequest, IndependentTreatmentItem,
    PatientProfile, StaffNotification, VisitAppointment, normalize_lead_phone,
)
from .forms import visit_appointment_time_choices
from .device_bundle_checkout import quote_device_identity
from .independent_treatment_attribution import existing_flower_for_patient


def _profile(request):
    p=getattr(request.user,'profile',None)
    if not p or not p.is_active or not request.user.is_active:
        raise PermissionDenied('حساب پرسنلی فعال نیست.')
    if p.role not in ('consultant','doctor','admin','internal_manager','manager') and not request.user.is_superuser:
        raise PermissionDenied('دسترسی به خدمات مستقل مجاز نیست.')
    return p


def _is_doctor(request, profile):
    # Technical administrator permissions are not a medical qualification.
    # An approval must be attributed to an active clinician account.
    return profile.role == 'doctor'


def _can_view(request, profile, row):
    return bool(request.user.is_superuser or _is_executive_doctor(request.user)
                or profile.role in ('admin','internal_manager')
                or (profile.branch_id==row.branch_id
                    and profile.role in ('doctor','manager','consultant')))


def _can_edit(request, profile, row):
    return bool(
        profile.role=='consultant' and row.consultant_id==request.user.pk
        and profile.branch_id==row.branch_id
    ) or bool(request.user.is_superuser or profile.role=='admin')


def _can_review(request, profile, row):
    return bool(_is_doctor(request,profile) and (
        request.user.is_superuser or _is_executive_doctor(request.user)
        or profile.branch_id==row.branch_id
    ))


def _branch_for_creator(request, profile):
    if profile.role=='consultant':
        branch=profile.branch
    else:
        branch=profile.branch or Branch.objects.filter(is_active=True).first()
    if not branch or not branch.is_active:
        raise PermissionDenied('شعبه فعال مشخص نشده است.')
    return branch


def _patient_for_branch(request, profile, branch, *, patient_id='', phone='', name=''):
    if str(patient_id).isdigit():
        patient=get_object_or_404(PatientProfile,pk=int(patient_id))
    else:
        number=normalize_lead_phone(phone)
        if len(number)<10 or not name.strip():
            raise ValueError('نام بیمار و شماره موبایل معتبر لازم است.')
        patient=PatientProfile.objects.filter(phone=number).first()
        if not patient:
            patient=PatientProfile.objects.create(
                full_name=name.strip()[:140], phone=number,
                home_branch=branch, created_by=request.user,
            )
    # Do not let a consultant silently take over patients from other branches.
    if patient.home_branch_id and patient.home_branch_id!=branch.pk and not (
        request.user.is_superuser or profile.role in ('admin','internal_manager')
    ):
        from .models import VisitAppointment
        if not VisitAppointment.objects.filter(branch=branch,phone=patient.phone).exists():
            raise PermissionDenied('این بیمار به شعبه دیگری تعلق دارد؛ ارجاع شعبه را از مدیریت دریافت کنید.')
    return patient


def _choices(branch):
    return {
        'devices':_catalog_options('device',branch,DEVICE_OPTIONS),
        'lipolytics':_catalog_options('lipolytic',branch,('لیپولیتیک',)),
        'areas':BODY_AREAS,
    }


def _redirect(row):
    return redirect('independent_treatment_detail',pk=row.pk)


@login_required
@require_http_methods(['GET','POST'])
def independent_treatment_home(request):
    profile=_profile(request)
    can_create=(profile.role=='consultant' or request.user.is_superuser or profile.role=='admin')
    branch=_branch_for_creator(request,profile) if can_create else profile.branch
    if request.method=='POST':
        if not can_create:
            raise PermissionDenied('ثبت پیشنهاد درمان برای این نقش فعال نیست.')
        patient_id=(request.POST.get('patient_id') or '').strip()
        name=(request.POST.get('full_name') or '').strip()
        phone=(request.POST.get('phone') or '').strip()
        if not patient_id and (not name or len(normalize_lead_phone(phone))<10):
            messages.error(request,'نام و شماره موبایل معتبر بیمار را وارد کنید.')
        else:
            with transaction.atomic():
                try:
                    patient=_patient_for_branch(
                        request,profile,branch,
                        patient_id=patient_id,phone=phone,name=name,
                    )
                except ValueError as exc:
                    messages.error(request,str(exc))
                else:
                    lead, flower_user_id=existing_flower_for_patient(patient)
                    row=IndependentTreatmentRequest.objects.create(
                        patient=patient, branch=branch, consultant=request.user,
                        attributed_lead=lead, call_center_owner_id=flower_user_id,
                    )
                    messages.success(request,'پیشنهاد مستقل ساخته شد؛ این اقدام ویزیت پزشک ثبت نمی‌کند.')
                    return _redirect(row)
        return redirect('independent_treatment_home')
    rows=IndependentTreatmentRequest.objects.select_related('patient','branch','consultant','call_center_owner')
    if not (request.user.is_superuser or profile.role in ('admin','internal_manager')):
        rows=rows.filter(branch_id=profile.branch_id)
        if profile.role=='consultant':
            rows=rows.filter(consultant=request.user)
    selected_patient=None
    if can_create and str(request.GET.get('patient') or '').isdigit():
        selected_patient=PatientProfile.objects.filter(pk=int(request.GET['patient'])).first()
        if selected_patient and selected_patient.home_branch_id not in (None,branch.pk) and profile.role=='consultant':
            selected_patient=None
    return render(request,'core/independent_treatment_home.html',{
        'can_create':can_create,'branch':branch,
        'selected_patient':selected_patient,'requests':rows[:80],
    })


@login_required
@transaction.atomic
@require_http_methods(['GET','POST'])
def independent_treatment_detail(request,pk):
    profile=_profile(request)
    row=get_object_or_404(
        IndependentTreatmentRequest.objects.select_related(
            'patient','branch','consultant','medical_reviewed_by','actual_appointment',
        ).select_for_update(of=('self',)) if request.method=='POST'
        else IndependentTreatmentRequest.objects.select_related(
            'patient','branch','consultant','medical_reviewed_by','actual_appointment',
        ),
        pk=pk,
    )
    if not _can_view(request,profile,row):
        raise PermissionDenied('این پیشنهاد درمان مربوط به شعبه شما نیست.')
    can_edit=_can_edit(request,profile,row)
    can_review=_can_review(request,profile,row)
    choices=_choices(row.branch)
    device_names={o['name'] for o in choices['devices']}
    lipo_names={o['name'] for o in choices['lipolytics']}
    if request.method=='POST':
        action=(request.POST.get('action') or '').strip()
        if action in ('add_item','remove_item','submit') and not can_edit:
            raise PermissionDenied('فقط مشاور ثبت‌کننده می‌تواند پیشنهاد خودش را ویرایش کند.')
        if action in ('approve','reject') and not can_review:
            raise PermissionDenied('تصمیم پزشکی فقط توسط پزشک مجاز قابل ثبت است.')
        if action=='add_item':
            if row.status not in ('draft','rejected'):
                messages.error(request,'پیشنهاد ارسال شده؛ ابتدا باید پزشک آن را برگرداند.')
            else:
                kind=(request.POST.get('kind') or '').strip()
                title=(request.POST.get('title') or '').strip()
                area=(request.POST.get('area') or '').strip()
                try:
                    quantity=int(request.POST.get('quantity') or '1')
                    units=int(request.POST.get('units_per_session') or '1')
                    if not (1<=quantity<=40 and 1<=units<=12):
                        raise ValueError()
                except ValueError:
                    messages.error(request,'تعداد جلسات یا واحدهای هر جلسه معتبر نیست.')
                    return _redirect(row)
                if kind not in ('device','lipolytic') or title not in (
                    device_names if kind=='device' else lipo_names
                ):
                    messages.error(request,'خدمت را از فهرست معتبر دستگاه یا لیپولیتیک شعبه انتخاب کنید.')
                elif area not in ('',*BODY_AREAS):
                    messages.error(request,'ناحیه را از فهرست معتبر پزشک انتخاب کنید.')
                else:
                    try:
                        price=(device_unit_price(title,row.branch) if kind=='device'
                               else to_toman_from_million(request.POST.get('unit_price_million')))
                    except ValueError:
                        price=None
                    if not price or price<=0:
                        messages.error(request,'مبلغ معتبر خدمت لیپولیتیک را به میلیون تومان وارد کنید.')
                    else:
                        IndependentTreatmentItem.objects.create(
                            request=row,kind=kind,title=title,area=area,
                            quantity=quantity,units_per_session=units,
                            unit_price_toman=price,
                            note=(request.POST.get('item_note') or '').strip()[:2000],
                        )
                        row.status='draft'
                        row.medical_reviewed_by=None
                        row.medical_reviewed_at=None
                        row.medical_note=''
                        row.save(update_fields=['status','medical_reviewed_by','medical_reviewed_at','medical_note','updated_at'])
                        messages.success(request,'خدمت به پیشنهاد مشاور اضافه شد؛ هنوز تجویز پزشکی نیست.')
        elif action=='remove_item':
            if row.status not in ('draft','rejected'):
                messages.error(request,'ردیف پس از ارسال به پزشک قابل حذف نیست.')
            else:
                row.items.filter(pk=request.POST.get('item_id')).delete()
                messages.success(request,'ردیف از پیشنهاد حذف شد.')
        elif action=='submit':
            if row.status not in ('draft','rejected'):
                messages.error(request,'این درخواست قبلاً ارسال شده است.')
            elif not row.items.exists():
                messages.error(request,'ابتدا حداقل یک دستگاه یا لیپولیتیک ثبت کنید.')
            else:
                row.status='pending_review'
                row.consultant_note=(request.POST.get('consultant_note') or '').strip()[:2000]
                row.save(update_fields=['status','consultant_note','updated_at'])
                doctors=EmployeeProfile.objects.filter(
                    role='doctor',branch=row.branch,is_active=True,user__is_active=True,
                ).select_related('user')
                for doctor in doctors:
                    StaffNotification.objects.create(
                        user=doctor.user,title='بررسی پیشنهاد خارج از چرخه',
                        message=f'{row.patient.full_name} · درخواست #{row.pk} نیازمند تصمیم پزشکی است.',
                        notification_type='independent_treatment',
                        related_date=timezone.localdate(),
                    )
                messages.success(request,'پیشنهاد برای بررسی پزشکی ارسال شد؛ هیچ ویزیت انجام‌شده‌ای ثبت نشده است.')
        elif action in ('approve','reject'):
            if row.status!='pending_review':
                messages.error(request,'فقط درخواست در انتظار بررسی، قابل تصمیم‌گیری است.')
            else:
                note=(request.POST.get('medical_note') or '').strip()[:2500]
                attested=request.POST.get('clinical_review_attested')=='1'
                if len(note)<12:
                    messages.error(request,'پزشک باید دلیل و نتیجه بررسی را با جزئیات کافی ثبت کند.')
                elif action=='approve' and not attested:
                    messages.error(request,'تأیید پزشکی نیازمند تأیید صریح انجام ارزیابی بالینی لازم است.')
                else:
                    row.status='approved' if action=='approve' else 'rejected'
                    row.medical_note=note
                    row.medical_reviewed_by=request.user
                    row.medical_reviewed_at=timezone.now()
                    row.save(update_fields=['status','medical_note','medical_reviewed_by','medical_reviewed_at','updated_at'])
                    StaffNotification.objects.create(
                        user=row.consultant,title='نتیجه بررسی پیشنهاد مستقل',
                        message=f'درخواست #{row.pk} بیمار {row.patient.full_name}: {row.get_status_display()}',
                        notification_type='independent_treatment',related_date=timezone.localdate(),
                    )
                    messages.success(request,'تصمیم پزشک با نام و تاریخ ثبت شد.')
        elif action=='schedule':
            if not can_edit:
                raise PermissionDenied('ثبت نوبت واقعی فقط برای مشاور ثبت‌کننده است.')
            if row.status!='approved' or not row.medical_reviewed_by_id or row.actual_appointment_id:
                messages.error(request,'تا تأیید واقعی پزشک و قبل از نوبت‌دهی قبلی، ثبت نوبت مجاز نیست.')
            else:
                raw_day=(request.POST.get('appointment_date') or '').strip()
                raw_time=(request.POST.get('appointment_time') or '').strip()
                try:
                    from .staff_dates import parse_staff_date
                    day=(parse_staff_date(request.POST.get('appointment_date_local'),row.branch.country)
                         if 'appointment_date_local' in request.POST else date.fromisoformat(raw_day))
                    tm=datetime.strptime(raw_time,'%H:%M').time()
                except ValueError:
                    messages.error(request,'تاریخ یا ساعت معتبر انتخاب کنید.')
                    return _redirect(row)
                allowed={k for k,_ in visit_appointment_time_choices()}
                if day<timezone.localdate() or day.weekday()==4 or raw_time not in allowed:
                    messages.error(request,'تاریخ گذشته، روز جمعه یا ساعت خارج از تقویم مجاز نیست.')
                    return _redirect(row)
                if VisitAppointment.objects.filter(
                    branch=row.branch,appointment_date=day,appointment_time=tm,
                ).exclude(status__in=('cancelled','no_show')).exists():
                    messages.error(request,'این ساعت رزرو شده است؛ ساعت آزاد دیگری انتخاب کنید.')
                    return _redirect(row)
                try:
                    with transaction.atomic():
                        # Preserve the patient's pre-existing call-center flower.
                        # If a lead was assigned after initial proposal creation,
                        # recover it now; never attribute income to the consultant.
                        lead=row.attributed_lead
                        flower_user_id=row.call_center_owner_id
                        if not flower_user_id:
                            lead,flower_user_id=existing_flower_for_patient(row.patient)
                        if flower_user_id:
                            row.attributed_lead=lead
                            row.call_center_owner_id=flower_user_id
                        appt=VisitAppointment.objects.create(
                            branch=row.branch,full_name=row.patient.full_name,
                            phone=row.patient.phone,lead=lead if flower_user_id else None,
                            service='خدمات خارج از چرخه',
                            appointment_date=day,appointment_time=tm,
                            status='booked',care_stage='payment',source='independent',
                            notes=(f'نوبت واقعی مربوط به درخواست مستقل #{row.pk}. '
                                   'تأیید پزشکی جداگانه ثبت شده است؛ '
                                   'هیچ ویزیت پزشک انجام‌شده‌ای در این مسیر ثبت نشده است.'),
                            created_by=request.user,
                        )
                        total=row.total_toman
                        plan=ConsultationPlan.objects.create(
                            appointment=appt,consultant=row.consultant,status='finalized',
                            subtotal_toman=total,final_amount_toman=total,
                            note=f'درخواست مستقل #{row.pk} · تأیید پزشکی: {row.medical_reviewed_by.get_full_name() or row.medical_reviewed_by.username}',
                            finalized_at=timezone.now(),
                        )
                        for ix,item in enumerate(row.items.all(),start=1):
                            code,unit=quote_device_identity(item.title) if item.kind=='device' else ('','')
                            ConsultationPlanItem.objects.create(
                                plan=plan,kind=item.kind,source='consultant',
                                title=item.title,area=item.area,quantity=item.quantity,
                                units_per_session=item.units_per_session,
                                unit_price_toman=item.unit_price_toman,
                                catalog_tariff_toman=item.unit_price_toman if item.kind=='device' else None,
                                device_schedule_code=code,device_quote_unit=unit,
                                sort_order=ix*10,note=item.note,
                                doctor_snapshot={
                                    'independent_request_id':row.pk,
                                    'medical_reviewed_by':row.medical_reviewed_by_id,
                                    'medical_reviewed_at':row.medical_reviewed_at.isoformat(),
                                    'medical_review_note':row.medical_note,
                                    'is_doctor_visit':False,
                                },
                            )
                        row.actual_appointment=appt
                        row.status='scheduled'
                        row.save(update_fields=[
                            'actual_appointment','status','attributed_lead',
                            'call_center_owner','updated_at',
                        ])
                        # Notify reception of the REAL, scheduled appointment;
                        # it is never reported as an already-performed doctor visit.
                        for secretary in EmployeeProfile.objects.filter(
                            branch=row.branch,role='receptionist',
                            is_active=True,user__is_active=True,
                        ).select_related('user'):
                            StaffNotification.objects.create(
                                user=secretary.user,
                                title='نوبت واقعی خدمات مستقل ثبت شد',
                                message=f'{row.patient.full_name} · {day.isoformat()} '
                                        f'{raw_time} · درخواست مستقل #{row.pk}',
                                notification_type='appointment',
                                related_date=day,
                            )
                except IntegrityError:
                    messages.error(request,'نوبت هم‌زمان توسط فرد دیگری رزرو شد؛ ساعت دیگری انتخاب کنید.')
                else:
                    messages.success(request,'نوبت واقعی ساخته شد. برای ثبت دریافت وجه به مالی مراجعه کنید.')
        else:
            messages.error(request,'دستور ناشناخته است.')
        return _redirect(row)

    items=list(row.items.all())
    received=Decimal(0)
    if row.actual_appointment_id:
        received=FinancialTransaction.objects.filter(
            appointment_id=row.actual_appointment_id,source='manual',
            entry_type='inc',review_status='approved',
        ).aggregate(total=Sum('amount'))['total'] or Decimal(0)
    return render(request,'core/independent_treatment_detail.html',{
        'case':row,'items':items,'can_edit':can_edit,'can_review':can_review,
        'device_options':choices['devices'],'lipolytic_options':choices['lipolytics'],
        'body_areas':choices['areas'],'appointment_times':visit_appointment_time_choices(),
        'flower_owner':row.call_center_owner,
        'received_toman':received/Decimal(10),
        'finance_complete':bool(row.actual_appointment_id and received>=row.total_toman*10),
    })
