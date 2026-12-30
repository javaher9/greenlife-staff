"""Private staff workflow. No account/payroll or payment mutation."""
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST
from django.views.decorators.csrf import csrf_protect

from .family_benefits import can_view_payroll, can_manage_global
from .private_payroll_policy import injection_toman
from .models import (AuditLog, LipolyticPerformedSession, PatientLipolyticProgram,
                     PatientProfile, TreatmentCatalogItem, VisitAppointment,
                     lead_phone_variants, normalize_lead_phone)


def _global_review(user, profile):
    return bool(profile.role in ('admin','internal_manager') or user.is_superuser or user.username.lower() in settings.EXECUTIVE_USERNAMES)

def _management(user, profile):
    return _global_review(user, profile) or (profile.role == 'manager' and bool(profile.branch_id))


def _role(user, review=False):
    profile = getattr(user, 'profile', None)
    if not (user.is_active and profile and profile.is_active):
        raise PermissionDenied
    if profile.branch_id and profile.role in ('consultant','doctor') and not review:
        return profile.role, profile
    if review and can_view_payroll(user):
        return 'reviewer',profile
    if _management(user,profile):
        return 'reviewer', profile
    raise PermissionDenied


def _identity(visit, patient):
    phone = normalize_lead_phone(patient.phone)
    return bool(phone and phone == normalize_lead_phone(visit.phone)
                and PatientProfile.objects.filter(phone__in=lead_phone_variants(phone)).count() == 1
                and (not visit.lead_id or normalize_lead_phone(visit.lead.phone) == phone))


def _actual(visit):
    return visit.visit_mode == 'in_person' and visit.status in ('arrived','completed') and visit.appointment_date <= timezone.localdate()


def _eligible_program(program, visit, patient):
    return (program.patient_id == patient.pk and program.appointment_id
            and program.appointment.branch_id == visit.branch_id
            and _identity(program.appointment, patient)
            and program.appointment.status not in ('cancelled','no_show')
            and program.appointment.appointment_date <= visit.appointment_date
            and program.prescribed_by_id and program.status in ('planned','active')
            and program.sessions_completed < program.sessions_prescribed)


def _doctors(branch_id):
    return User.objects.filter(is_active=True, profile__is_active=True,
                               profile__role='doctor', profile__branch_id=branch_id).order_by('first_name','last_name','username')


def _rate(program, branch_id, performed_on):
    name = program.protocol_name.strip()
    # Existing shared catalog and an explicitly approved private eligible-protocol
    # list are both required; unknown or unconfigured policy cannot pay.
    catalog = TreatmentCatalogItem.objects.filter(category='lipolytic', name__iexact=name)
    local = catalog.filter(branch_id=branch_id).first()
    known = local if local else catalog.filter(branch__isnull=True).first()
    rate=injection_toman(performed_on,name)
    return rate if known and known.is_active and rate is not None else 0


def _still_valid(row):
    return (row.appointment.branch_id == row.branch_id and row.program.patient_id == row.patient_id
            and row.program.appointment_id and row.program.appointment.branch_id == row.branch_id
            and _identity(row.appointment, row.patient) and _identity(row.program.appointment, row.patient)
            and _actual(row.appointment) and row.appointment.appointment_date == row.performed_on
            and row.program.status != 'cancelled')


def candidate_toman(row):
    """Read-only candidate, manager decision and payment are separate concepts."""
    if row.status!='confirmed' or row.review_status=='rejected' or not _still_valid(row):return 0
    if row.review_status=='approved':return row.candidate_rate_toman
    return _rate(row.program,row.branch_id,row.performed_on)


def approved_candidate_toman(row):
    """Only separately reviewed, still-valid candidates may enter future payroll preview."""
    return candidate_toman(row) if row.review_status == 'approved' else 0


def _audit(request, row, action, previous, reason=''):
    AuditLog.objects.create(actor=request.user, action='lipolytic_session_'+action,
        path=request.path[:255], method='POST', object_type='LipolyticPerformedSession', object_id=str(row.pk),
        summary='ثبت رویداد جلسه انجام‌شده', metadata={'before':previous,'after':_state(row),'reason':reason})


def _state(row):
    return dict(status=row.status, review=row.review_status, performer=row.performer_id,
                recorder=row.recorded_by_id, program=row.program_id, rate=row.candidate_rate_toman,
                branch=row.branch_id, appointment=row.appointment_id, protocol=row.protocol_snapshot,
                area=row.area_snapshot, performed_on=row.performed_on.isoformat(),
                confirmed_at=row.confirmed_at.isoformat() if row.confirmed_at else None,
                reviewed_by=row.reviewed_by_id, reviewed_at=row.reviewed_at.isoformat() if row.reviewed_at else None)


def _rows():
    return LipolyticPerformedSession.objects.select_related('patient','branch__country','appointment','appointment__lead',
        'program','program__appointment','program__appointment__lead','performer','recorded_by','reviewed_by')


@login_required
@require_http_methods(['GET','POST'])
@csrf_protect
def patient_lipolytic_sessions(request, patient_id):
    role, profile = _role(request.user)
    patient = get_object_or_404(PatientProfile, pk=patient_id)
    visits = VisitAppointment.objects.filter(phone__in=lead_phone_variants(patient.phone))
    rows = _rows().filter(patient=patient)
    if role != 'reviewer' or not _global_review(request.user, profile):
        visits = visits.filter(branch_id=profile.branch_id)
        rows = rows.filter(branch_id=profile.branch_id)
        if patient.home_branch_id != profile.branch_id and not visits.exists():
            raise PermissionDenied
    if role == 'doctor':
        rows = rows.filter(performer=request.user)
    if role != 'consultant' and request.method == 'POST':
        raise PermissionDenied
    if request.method == 'POST':
        if not all(request.POST.get(key,'').isdigit() for key in ('appointment','program','performer')):
            return HttpResponseBadRequest('انتخاب نوبت، نسخه و پزشک لازم است.')
        with transaction.atomic():
            visit = get_object_or_404(visits.select_for_update(), pk=request.POST.get('appointment','0'))
            program = get_object_or_404(PatientLipolyticProgram.objects.select_for_update().filter(patient=patient),
                                        pk=request.POST.get('program','0'))
            doctor = get_object_or_404(_doctors(profile.branch_id), pk=request.POST.get('performer','0'))
            if not _actual(visit) or not _identity(visit,patient):
                return HttpResponseBadRequest('نوبت حضوری و هویت قطعی بیمار لازم است.')
            existing = LipolyticPerformedSession.objects.select_for_update().filter(appointment=visit).first()
            if existing and existing.status not in ('rejected','cancelled'):
                if (existing.patient_id,existing.program_id,existing.performer_id,existing.recorded_by_id)==(patient.pk,program.pk,doctor.pk,request.user.pk):
                    return redirect('patient_lipolytic_sessions',patient_id=patient.pk)
                return HttpResponseBadRequest('این جلسه قبلاً ثبت شده است.')
            if existing and (existing.patient_id != patient.pk or existing.branch_id != profile.branch_id or existing.recorded_by_id != request.user.pk):
                raise PermissionDenied
            if not _eligible_program(program,visit,patient):
                return HttpResponseBadRequest('نسخه فعال همین بیمار و شعبه لازم است.')
            if existing and not request.POST.get('reason','').strip():
                return HttpResponseBadRequest('علت بازگشایی جلسه لازم است.')
            before = _state(existing) if existing else {}
            row = existing or LipolyticPerformedSession(appointment=visit,patient=patient,branch_id=profile.branch_id)
            row.program = program
            row.performer = doctor
            row.recorded_by = request.user
            row.protocol_snapshot = program.protocol_name
            row.area_snapshot = program.area
            row.performed_on = visit.appointment_date
            row.status = 'proposed'
            row.confirmed_at = None
            row.review_status = 'pending'
            row.reviewed_by = None
            row.reviewed_at = None
            row.candidate_rate_toman = _rate(program,profile.branch_id,visit.appointment_date)
            row.save()
            _audit(request,row,'reopen' if existing else 'propose',before,request.POST.get('reason','').strip()[:250])
        return redirect('patient_lipolytic_sessions',patient_id=patient.pk)
    eligible_visits = []
    programs = []
    if role == 'consultant':
        eligible_visits = [v for v in visits.filter(visit_mode='in_person',status__in=('arrived','completed'),
                          appointment_date__lte=timezone.localdate()).select_related('lead','branch__country')[:100] if _identity(v,patient)]
        programs = PatientLipolyticProgram.objects.filter(patient=patient,appointment__branch_id=profile.branch_id,
                            status__in=('planned','active'),prescribed_by__isnull=False).select_related('appointment')
    rows = list(rows[:100])
    if role == 'reviewer' and can_view_payroll(request.user):
        for row in rows:
            row.current_candidate = candidate_toman(row)
    return render(request,'core/lipolytic_sessions.html',dict(patient=patient,role=role,rows=rows,
                  visits=eligible_visits,programs=programs,doctors=_doctors(profile.branch_id) if role=='consultant' else [],
                  selected_visit=request.GET.get('visit',''),payroll_access=can_view_payroll(request.user),payroll_manage=can_manage_global(request.user)))


@login_required
def lipolytic_sessions_from_visit(request, appointment_id):
    role, profile = _role(request.user)
    if role != 'consultant':
        raise PermissionDenied
    visit = get_object_or_404(VisitAppointment,pk=appointment_id,branch_id=profile.branch_id)
    patients = list(PatientProfile.objects.filter(phone__in=lead_phone_variants(visit.phone))[:2])
    if len(patients)!=1 or not _identity(visit,patients[0]):
        return HttpResponseBadRequest('هویت پرونده باید ابتدا در پرونده 360 تعیین شود.')
    return redirect(reverse('patient_lipolytic_sessions',args=[patients[0].pk])+f'?visit={visit.pk}')


@login_required
def lipolytic_session_queue(request):
    role, profile = _role(request.user, review=request.GET.get('review')=='1')
    rows = _rows()
    if role == 'doctor':
        rows = rows.filter(branch_id=profile.branch_id,performer=request.user,status='proposed')
    elif role == 'reviewer':
        if not _global_review(request.user,profile) and not can_view_payroll(request.user):
            rows = rows.filter(branch_id=profile.branch_id)
        rows = rows.filter(status='confirmed')
        if request.GET.get('history') != '1':
            rows = rows.filter(review_status='pending')
    else:
        raise PermissionDenied
    rows = list(rows[:100])
    if role == 'reviewer' and can_view_payroll(request.user):
        for row in rows:
            row.current_candidate = candidate_toman(row)
    return render(request,'core/lipolytic_sessions.html',dict(role=role,rows=rows,payroll_access=can_view_payroll(request.user),payroll_manage=can_manage_global(request.user),hide_patient=not _management(request.user,profile) and role=='reviewer'))


@login_required
@require_POST
@csrf_protect
def lipolytic_session_action(request, pk):
    action = request.POST.get('action','')
    financial_action=action in ('approve_pay','reject_pay','reset_pay')
    if financial_action and not can_manage_global(request.user):raise PermissionDenied
    role, profile = _role(request.user, review=action in ('approve_pay','reject_pay','reset_pay') or (action=='cancel' and request.POST.get('review')=='1'))
    reason = request.POST.get('reason','').strip()[:250]
    with transaction.atomic():
        row = get_object_or_404(LipolyticPerformedSession,pk=pk)
        visit = VisitAppointment.objects.select_for_update().get(pk=row.appointment_id)
        row = LipolyticPerformedSession.objects.select_for_update().get(pk=pk)
        program = PatientLipolyticProgram.objects.select_for_update().get(pk=row.program_id)
        row.appointment, row.program = visit, program
        before = _state(row)
        if role=='reviewer' and not (financial_action and can_manage_global(request.user)) and not _global_review(request.user,profile) and row.branch_id!=profile.branch_id:
            raise PermissionDenied
        if action in ('confirm','reject'):
            if role!='doctor' or row.performer_id!=request.user.pk or row.branch_id!=profile.branch_id:
                raise PermissionDenied
            target = 'confirmed' if action=='confirm' else 'rejected'
            if row.status == target:
                return redirect('lipolytic_session_queue')
            if row.status!='proposed' or (action=='reject' and not reason):
                return HttpResponseBadRequest('وضعیت یا علت رد نامعتبر است.')
            if action=='confirm':
                if not _still_valid(row) or not _eligible_program(program,visit,row.patient):
                    return HttpResponseBadRequest('نوبت یا نسخه برای تأیید معتبر نیست.')
                row.confirmed_at = timezone.now()
                program.sessions_completed += 1
                program.status = 'completed' if program.sessions_completed >= program.sessions_prescribed else 'active'
                program.save(update_fields=['sessions_completed','status'])
            row.status = target
        elif action in ('approve_pay','reject_pay'):
            if role!='reviewer' or request.user.pk in (row.performer_id,row.recorded_by_id):
                raise PermissionDenied
            target = 'approved' if action=='approve_pay' else 'rejected'
            if row.status != 'confirmed' or (action=='approve_pay' and (not _still_valid(row) or not candidate_toman(row))):
                return HttpResponseBadRequest('نامزد قابل تأیید نیست.')
            if row.review_status == target:
                return redirect('lipolytic_session_queue')
            if row.review_status!='pending' or (action=='reject_pay' and not reason):
                return HttpResponseBadRequest('برای بررسی مجدد ابتدا تصمیم قبلی را بازگشایی کنید.')
            if target=='approved':row.candidate_rate_toman=candidate_toman(row)
            row.review_status = target
            row.reviewed_by = request.user
            row.reviewed_at = timezone.now()
        elif action=='reset_pay':
            if role!='reviewer' or request.user.pk in (row.performer_id,row.recorded_by_id):
                raise PermissionDenied
            if row.status!='confirmed' or not reason or row.review_status=='pending':
                return HttpResponseBadRequest('علت و تصمیم قبلی لازم است.')
            row.review_status='pending'
            row.reviewed_at=None
            row.reviewed_by=None
        elif action=='cancel':
            if role=='reviewer' and not _management(request.user,profile):raise PermissionDenied
            if role=='consultant':
                if row.recorded_by_id!=request.user.pk or row.branch_id!=profile.branch_id or row.status!='proposed':
                    raise PermissionDenied
            elif role!='reviewer' or request.user.pk in (row.performer_id,row.recorded_by_id):
                raise PermissionDenied
            if not reason or row.status not in ('proposed','confirmed') or row.review_status!='pending':
                return HttpResponseBadRequest('ابتدا تصمیم حقوق را بازگشایی کنید؛ علت لازم است.')
            if row.status=='confirmed':
                if program.sessions_completed<1:
                    return HttpResponseBadRequest('شمارنده تاریخی نیاز به بررسی دارد.')
                program.sessions_completed -= 1
                if program.status!='cancelled':
                    program.status='active'
                program.save(update_fields=['sessions_completed','status'])
            row.status='cancelled'
            row.confirmed_at=None
        else:
            return HttpResponseBadRequest('عملیات نامعتبر.')
        row.save()
        _audit(request,row,action,before,reason)
    if action=='cancel':
        return redirect('patient_lipolytic_sessions',patient_id=row.patient_id)
    if role=='reviewer':
        return redirect(reverse('lipolytic_session_queue')+'?review=1')
    return redirect('lipolytic_session_queue')
