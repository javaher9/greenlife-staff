from decimal import Decimal, InvalidOperation
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.db import transaction
from django.utils import timezone
from .models import PatientProfile, BodyAnalysisRecord, EmployeeProfile, VisitAppointment, VisitPreparation, lead_phone_variants
from .visit_preparation import readiness_for

FIELDS = [('weight_kg','وزن (kg)'),('inbody_score','امتیاز'),('skeletal_muscle_kg','عضلات (kg)'),('fat_kg','چربی (kg)'),('whr','نسبت دور کمر به باسن'),('visceral_fat','چربی احشایی')]

@login_required
def scan_station(request):
    profile = getattr(request.user, 'profile', None)
    if not profile or profile.role not in ('scan_station','receptionist','admin','internal_manager','manager'):
        raise PermissionDenied
    branch = profile.branch
    if not branch and profile.role not in ('admin','internal_manager'):
        raise PermissionDenied('شعبه حساب اسکن مشخص نشده است.')
    # Only patients checked in today appear here; no full patient-directory selector.
    queue = list(VisitAppointment.objects.filter(
        branch=branch, status='arrived', appointment_date=timezone.localdate()
    ).order_by('appointment_time','id')[:80]) if branch else []
    readiness_by_id = readiness_for(queue)
    for appointment in queue:
        readiness = readiness_by_id[appointment.pk]
        appointment.preparation_state = readiness.state
        if readiness.state == 'legacy':
            appointment.scan_completed = BodyAnalysisRecord.objects.filter(
                patient__phone__in=lead_phone_variants(appointment.phone),
                measurements__scan_appointment_id=appointment.pk,
            ).exists()
        else:
            appointment.scan_completed = readiness.state == 'ready'
    staff = EmployeeProfile.objects.filter(user__is_active=True,is_active=True).exclude(role__in=['scan_station','referrer'])
    if branch:
        staff = staff.filter(branch=branch)
    staff = staff.select_related('user').order_by('user__first_name','user__last_name')
    default_staff = staff.filter(role='receptionist').first()
    if request.method == 'POST':
        return _submit_scan(request, branch, staff)
    return render(request,'core/scan_station.html',{'queue':queue,'staff':staff,'default_staff':default_staff,'branch':branch,'fields':FIELDS,'body_progress_enabled':getattr(settings,'BODY_PROGRESS_UPLOAD_ENABLED',False)})


@transaction.atomic
def _submit_scan(request, branch, staff):
    appointment = get_object_or_404(
        VisitAppointment.objects.select_for_update(), pk=request.POST.get('appointment_id'),
        branch=branch, status='arrived', appointment_date=timezone.localdate()
    )
    preparation = VisitPreparation.objects.filter(appointment=appointment).select_related('canonical_patient').first()
    if preparation:
        if not request.user.is_active or not request.user.profile.is_active:
            raise PermissionDenied
        readiness = readiness_for([appointment])[appointment.pk]
        if readiness.intake_at is None:
            messages.error(request,'ابتدا فرم اولیهٔ همین ویزیت را تکمیل کنید.')
            return redirect('scan_station')
        duplicate = readiness.state == 'ready'
        patient = preparation.canonical_patient
    else:
        patient = PatientProfile.objects.filter(phone__in=lead_phone_variants(appointment.phone)).order_by('id').first()
        duplicate = bool(patient and BodyAnalysisRecord.objects.filter(
            patient=patient, measurements__scan_appointment_id=appointment.pk,
        ).exists())
    if patient is None:
        messages.error(request,'پرونده ۳۶۰ این مراجع هنوز ایجاد نشده است.')
        return redirect('scan_station')
    if duplicate:
        messages.error(request,'اسکن این نوبت قبلاً ثبت شده است.')
        return redirect('scan_station')
    operator = get_object_or_404(staff,pk=request.POST.get('operator_id'))
    values = {}
    try:
        for key,_ in FIELDS:
            raw=request.POST.get(key,'').strip()
            if not raw:
                raise ValueError('تمام شش فاکتور الزامی است.')
            value=Decimal(raw)
            if not value.is_finite() or value < 0:
                raise ValueError('مقادیر باید عدد مثبت یا صفر باشند.')
            values[key]=value
        if values['whr'] > 5:
            raise ValueError('نسبت دور کمر به باسن معتبر نیست.')
    except (InvalidOperation,ValueError) as exc:
        messages.error(request,str(exc) or 'مقادیر نامعتبر هستند.')
    else:
        BodyAnalysisRecord.objects.create(
            patient=patient, recorded_at=timezone.now(),
            weight_kg=values['weight_kg'],inbody_score=values['inbody_score'],
            skeletal_muscle_kg=values['skeletal_muscle_kg'],
            visceral_fat=values['visceral_fat'],
            measurements={'fat_kg':str(values['fat_kg']),'whr':str(values['whr']),
                          'scan_operator_id':operator.pk,'scan_operator_name':operator.user.get_full_name() or operator.user.username,
                          'scan_branch_id':branch.pk if branch else None,'scan_appointment_id':appointment.pk},
            recorded_by=request.user)
        messages.success(request,'اسکن و آنالیز ثبت شد.')
        return redirect('scan_station')
    return redirect('scan_station')
