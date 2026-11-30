"""Independent, opt-in patient intake. Arrival NEVER sends a link automatically."""
import hashlib
import secrets
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie

from core.appointment_views import _can_edit_appointment
from core.models import AuditLog, EmployeeProfile, StaffNotification, VisitAppointment, normalize_lead_phone
from core.sms import SmsGatewayError, send_sms
from django.views.decorators.http import require_http_methods, require_safe

from .forms import GeneralIntakeForm, WeightIntakeForm
from .models import IntakeInvitation

CONSENT_VERSION = 'intake-2026-10-v1'
WEIGHT_TERMS = ('لاغری', 'کاهش وزن', 'کاهش سایز', 'تناسب اندام', 'چربی سوز', 'چربی‌سوز', 'فرم دهی بدن', 'فرم‌دهی بدن')
def _weight_appointment(appointment):
    return any(term in (appointment.service or '') for term in WEIGHT_TERMS)

def _digest(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


@login_required
@csrf_protect
def send_link(request, pk):
    if request.method != 'POST':
        raise PermissionDenied('ارسال لینک فقط با درخواست ثبت مجاز است.')
    profile = getattr(request.user, 'profile', None)
    if not profile or not profile.is_active or profile.role not in ('receptionist', 'call_center'):
        raise PermissionDenied('دسترسی فقط برای منشی و کال‌سنتر است.')
    ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    destination = reverse('dashboard' if request.POST.get('next') == 'dashboard' else 'appointment_schedule')
    with transaction.atomic():
        appointments = VisitAppointment.objects.select_for_update()
        if profile.role == 'receptionist':
            appointments = appointments.filter(branch_id=profile.branch_id, status='arrived')
        else:
            appointments = appointments.filter(status='booked')
        appointment = get_object_or_404(appointments, pk=pk)
        if not _can_edit_appointment(request, appointment):
            raise Http404
        if profile.role == 'call_center' and request.POST.get('next') == 'lead' and appointment.lead_id:
            destination = reverse('call_center_lead', args=[appointment.lead_id])
        invitation = IntakeInvitation.objects.select_for_update().filter(appointment=appointment).first()
        if invitation and invitation.completed_at:
            if ajax:
                return JsonResponse({'ok': True, 'status': 'complete', 'message': 'فرم اولیه تکمیل شده است.'})
            messages.info(request, 'فرم اطلاعات اولیه قبلاً تکمیل شده است.')
            return redirect(destination)
        if invitation and invitation.delivery_in_progress:
            if ajax:
                return JsonResponse({'ok': True, 'status': 'pending', 'message': 'ارسال پیامک در حال انجام است.'})
            messages.info(request, 'ارسال پیامک در حال انجام است.')
            return redirect(destination)
        if invitation and invitation.sent_at and invitation.sms_status == 'accepted' and invitation.expires_at > timezone.now() and not request.POST.get('resend'):
            if ajax:
                return JsonResponse({'ok': True, 'status': 'sent', 'message': 'لینک فرم قبلاً ارسال شده است.'})
            messages.info(request, 'لینک قبلاً ارسال شده است. برای ارسال دوباره از دکمه مجدد استفاده کنید.')
            return redirect(destination)
        token = secrets.token_urlsafe(32)
        if profile.role == 'call_center':
            token = 'previsit-' + token
        expiry = timezone.now() + timedelta(hours=24)
        if appointment.status == 'booked':
            appointment_time = timezone.make_aware(datetime.combine(
                appointment.appointment_date, appointment.appointment_time,
            ))
            expiry = max(expiry, appointment_time + timedelta(hours=24))
        if invitation is None:
            invitation = IntakeInvitation(appointment=appointment)
        invitation.token_hash = _digest(token)
        invitation.expires_at = expiry
        invitation.sent_by = request.user
        invitation.sms_status = 'pending'
        invitation.sent_at = timezone.now()
        invitation.started_at = None
        invitation.save()
        appointment_id = appointment.pk
        phone = appointment.phone
        dispatched_hash = invitation.token_hash
    # SMS dispatch occurs only AFTER database commit; a failure does not revert reception.
    public_url = settings.PUBLIC_BASE_URL + reverse('intake_public_form', args=[token])
    # Keep the intake invitation within one GSM-7 SMS segment. Long Persian
    # messages containing a URL can be split into multiple segments or filtered
    # by the carrier before reaching the handset.
    text = f'GreenLife form: {public_url}'
    try:
        send_sms(phone, text, purpose='intake_link', created_by=request.user, appointment=appointment)
    except SmsGatewayError:
        IntakeInvitation.objects.filter(appointment_id=appointment_id, token_hash=dispatched_hash).update(sms_status='failed')
        status = 'failed'
        result = 'پیامک ارسال نشد. می‌توانید دوباره تلاش کنید.'
        if not ajax:
            messages.error(request, result)
    else:
        IntakeInvitation.objects.filter(appointment_id=appointment_id, token_hash=dispatched_hash).update(sms_status='accepted', sent_at=timezone.now())
        status = 'sent'
        result = 'لینک فرم اطلاعات اولیه ارسال شد.'
        if not ajax:
            messages.success(request, result)
    AuditLog.objects.create(actor=request.user, action='intake_link_sent', path=request.path,
        method=request.method, object_type='VisitAppointment', object_id=str(appointment_id),
        summary='ارسال دستی لینک فرم اولیه')
    if ajax:
        return JsonResponse({'ok': status != 'failed', 'status': status, 'message': result, 'error': result if status == 'failed' else ''},
                            status=502 if status == 'failed' else 200)
    return redirect(destination)


@require_safe
def legal_team(request):
    return render(request, 'intake/legal.html')


@require_safe
def real_estate(request):
    return render(request, 'intake/estate.html')


def _unavailable(request):
    return render(request, 'intake/unavailable.html', status=404)


def _confirmation(request, invitation):
    return render(request, 'intake/finished.html', {
        'me_url': settings.GREENLIFE_ME_URL,
        'at_clinic': invitation.appointment.status in ('arrived', 'completed'),
    })


@never_cache
@ensure_csrf_cookie
@csrf_protect
@require_http_methods(['GET', 'HEAD', 'POST'])
def intake_form(request, token, questions=False):
    if not 32 <= len(token) <= 128:
        return _unavailable(request)
    invitations = IntakeInvitation.objects.select_related('appointment').filter(
        token_hash=_digest(token), expires_at__gt=timezone.now(),
    ).exclude(appointment__status__in=('cancelled', 'no_show'))
    invitation = invitations.first()
    if not invitation:
        return _unavailable(request)
    if invitation.completed_at:
        return _confirmation(request, invitation)

    start_url = reverse('intake_questions', args=[token])
    if request.method != 'POST' and not questions:
        return render(request, 'intake/welcome.html', {
            'start_url': start_url, 'at_clinic': invitation.appointment.status == 'arrived',
        })
    if token.startswith('previsit-') and request.session.get('intake_phone_checked') != invitation.token_hash:
        error = None
        entered = ''
        if request.method == 'POST':
            entered = request.POST.get('intake_phone', '')[:40]
            phone = normalize_lead_phone(entered)
            if phone and phone == normalize_lead_phone(invitation.appointment.phone):
                request.session['intake_phone_checked'] = invitation.token_hash
                return redirect(start_url)
            error = 'شماره با نوبت مطابقت ندارد. شماره‌ای را وارد کنید که هنگام رزرو اعلام کردید.'
        return render(request, 'intake/phone.html', {
            'start_url': start_url, 'error': error, 'entered': entered,
        })
    if not invitation.started_at:
        invitations.filter(started_at__isnull=True).update(started_at=timezone.now())
    is_weight = _weight_appointment(invitation.appointment)
    form_class = WeightIntakeForm if is_weight else GeneralIntakeForm
    form = form_class(request.POST if request.method == 'POST' else None)
    if request.method != 'POST' or not form.is_valid():
        return render(request, 'intake/weight_form.html' if is_weight else 'intake/form.html', {
            'form': form, 'start_url': start_url,
        })
    with transaction.atomic():
        locked = invitations.select_for_update().first()
        if not locked or locked.expires_at <= timezone.now():
            return _unavailable(request)
        if not locked.completed_at:
            locked.answers = form.answers()
            locked.consent_version = CONSENT_VERSION
            locked.consent_at = locked.completed_at = timezone.now()
            locked.save(update_fields=['answers', 'consent_version', 'consent_at', 'completed_at'])
            staff = EmployeeProfile.objects.filter(role='receptionist', branch_id=locked.appointment.branch_id,
                                                   is_active=True, user__is_active=True)
            StaffNotification.objects.bulk_create([
                StaffNotification(user_id=profile.user_id, title='فرم اطلاعات اولیه تکمیل شد',
                                  message=f'{locked.appointment.full_name} فرم اطلاعات اولیه نوبت را تکمیل کرد.',
                                  notification_type='appointment', related_date=locked.appointment.appointment_date)
                for profile in staff
            ])
    if questions:
        return redirect('intake_public_form', token=token)
    return _confirmation(request, locked)
