"""Independent, opt-in patient intake. Arrival NEVER sends a link automatically."""
import base64
import hashlib
import re
import secrets
from datetime import datetime, timedelta
from io import BytesIO
from urllib.parse import urlencode

import qrcode
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.signing import Signer
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_http_methods, require_safe

from core.appointment_views import _can_edit_appointment
from core.models import AuditLog, EmployeeProfile, StaffNotification, VisitAppointment, normalize_lead_phone
from core.sms import SmsGatewayError, send_sms

from .forms import GeneralIntakeForm, WeightIntakeForm
from .models import IntakeInvitation

CONSENT_VERSION = 'intake-2026-10-v1'
WEIGHT_TERMS = ('لاغری', 'کاهش وزن', 'کاهش سایز', 'تناسب اندام', 'چربی سوز', 'چربی‌سوز', 'فرم دهی بدن', 'فرم‌دهی بدن')
def _weight_appointment(appointment):
    return any(term in (appointment.service or '') for term in WEIGHT_TERMS)

def _digest(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _repeat_token(invitation, previsit):
    # Keep existing links and an in-progress form valid on explicit redelivery.
    prefix = 'previsit-r1' if previsit else 'desk-r1'
    signature = Signer(salt='intake.redelivery.v1').signature(f'{prefix}.{invitation.pk}.{invitation.token_hash}')
    return f'{prefix}.{invitation.pk}.{signature}'


def _appointment_sms_phone(appointment):
    raw = str(appointment.phone or '').strip()
    if not re.fullmatch(r'[+0-9۰-۹٠-٩ ()\-]+', raw):
        return ''
    phone = normalize_lead_phone(raw)
    return phone if re.fullmatch(r'09[0-9]{9}', phone or '') else ''


def _invitation_expiry(appointment, now):
    expiry = now + timedelta(hours=24)
    if appointment.status == 'booked':
        visit_at = timezone.make_aware(datetime.combine(appointment.appointment_date, appointment.appointment_time))
        expiry = max(expiry, visit_at + timedelta(hours=24))
    return expiry


@login_required
@never_cache
@csrf_protect
@require_http_methods(['POST'])
def copy_link(request, pk):
    """Prepare the private, phone-verified appointment link; never send a message."""
    profile = getattr(request.user, 'profile', None)
    if not profile or not profile.is_active or not request.user.is_active or profile.role != 'call_center':
        raise PermissionDenied
    with transaction.atomic():
        appointment = get_object_or_404(VisitAppointment.objects.select_for_update().filter(status='booked', appointment_date__gte=timezone.localdate()), pk=pk)
        if not _can_edit_appointment(request, appointment):
            raise Http404
        if not _appointment_sms_phone(appointment):
            return JsonResponse({'ok': False, 'error': 'شماره موبایل ثبت‌شدهٔ نوبت معتبر نیست؛ ابتدا شماره را بررسی کنید.'}, status=400)
        invitation = IntakeInvitation.objects.select_for_update().filter(appointment=appointment).first()
        if invitation and invitation.completed_at:
            return JsonResponse({'ok': True, 'status': 'complete', 'message': 'فرم اولیه تکمیل شده است.'})
        if invitation and invitation.delivery_in_progress:
            return JsonResponse({'ok': False, 'error': 'ارسال پیامک در حال انجام است؛ کمی صبر کنید.'}, status=409)
        now = timezone.now()
        expiry = _invitation_expiry(appointment, now)
        if invitation and invitation.expires_at > now:
            token = _repeat_token(invitation, previsit=True)
            invitation.expires_at = max(expiry, invitation.expires_at)
            if invitation.sms_status not in ('accepted', 'resending', 'qr_ready'):
                invitation.sms_status = 'link_ready'
                invitation.sent_at = None
                invitation.sent_by = None
            invitation.save(update_fields=['expires_at', 'sms_status', 'sent_at', 'sent_by'])
        else:
            token = 'previsit-' + secrets.token_urlsafe(32)
            if not invitation:
                invitation = IntakeInvitation(appointment=appointment)
            invitation.token_hash = _digest(token)
            invitation.expires_at = expiry
            invitation.sms_status = 'link_ready'
            invitation.sent_at = invitation.sent_by = invitation.started_at = None
            invitation.save()
        # Log the fact, not the bearer token or a phone number.
        AuditLog.objects.create(actor=request.user, action='intake_link_prepared', path=request.path,
                                method='POST', object_type='VisitAppointment', object_id=str(appointment.pk),
                                summary='آماده‌سازی لینک خصوصی فرم اولیه؛ بدون ارسال پیامک')
        status = 'started' if invitation.started_at else ('sent' if invitation.sms_status == 'accepted' else 'link_ready')
    return JsonResponse({'ok': True, 'status': status, 'link': settings.PUBLIC_BASE_URL + reverse('intake_public_form', args=[token]),
                         'message': 'لینک خصوصی آماده است؛ این اقدام پیامکی ارسال نکرده است.'})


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
        if request.POST.get('next') == 'schedule':
            query = urlencode({'branch': appointment.branch_id, 'date': appointment.appointment_date.isoformat()})
            destination = f"{reverse('appointment_schedule')}?{query}"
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
        phone = _appointment_sms_phone(appointment)
        if not phone:
            error = 'شماره موبایل ثبت‌شدهٔ نوبت معتبر نیست؛ ابتدا شماره را بررسی کنید.'
            if ajax:
                return JsonResponse({'ok': False, 'status': 'failed', 'error': error}, status=400)
            messages.error(request, error)
            return redirect(destination)
        dispatch_time = timezone.now()
        expiry = _invitation_expiry(appointment, dispatch_time)
        reuse = invitation is not None and invitation.expires_at > dispatch_time
        already_sent = reuse and invitation.sms_status in ('accepted', 'resending')
        qr_only = reuse and invitation.sms_status == 'qr_ready'
        link_only = reuse and invitation.sms_status == 'link_ready'
        previous_sent_at = invitation.sent_at if already_sent else None
        previous_sender = invitation.sent_by_id if already_sent else None
        if reuse:
            token = _repeat_token(invitation, previsit=profile.role == 'call_center')
            invitation.expires_at = max(invitation.expires_at, expiry)
        else:
            token = ('previsit-' if profile.role == 'call_center' else '') + secrets.token_urlsafe(32)
            if invitation is None:
                invitation = IntakeInvitation(appointment=appointment)
            invitation.token_hash = _digest(token)
            invitation.expires_at = expiry
            invitation.started_at = None
        invitation.sent_by = request.user
        invitation.sms_status = 'resending' if already_sent else 'pending'
        invitation.sent_at = dispatch_time
        invitation.save()
        appointment_id = appointment.pk
        dispatched_hash = invitation.token_hash
    # SMS dispatch occurs only AFTER database commit; a failure does not revert reception.
    public_url = settings.PUBLIC_BASE_URL + reverse('intake_public_form', args=[token])
    # Keep the intake invitation within one GSM-7 SMS segment. Long Persian
    # messages containing a URL can be split into multiple segments or filtered
    # by the carrier before reaching the handset.
    text = f'GreenLife form: {public_url}'
    attempt = IntakeInvitation.objects.filter(appointment_id=appointment_id, token_hash=dispatched_hash, sent_at=dispatch_time)
    try:
        send_sms(phone, text, purpose='intake_link', created_by=request.user, appointment=appointment)
    except SmsGatewayError:
        previous_status = 'accepted' if already_sent else ('qr_ready' if qr_only else 'link_ready' if link_only else 'failed')
        attempt.update(sms_status=previous_status, sent_at=previous_sent_at, sent_by_id=previous_sender)
        status = 'failed'
        result = 'پیامک ارسال نشد. می‌توانید دوباره تلاش کنید.'
        if already_sent:
            result = 'ارسال مجدد انجام نشد. لینک قبلی همچنان قابل استفاده است.'
        if not ajax:
            messages.error(request, result)
    else:
        attempt.update(sms_status='accepted', sent_at=timezone.now())
        status = 'sent'
        result = 'درگاه پیامک لینک فرم اولیه را پذیرفت؛ تحویل به گوشی تأیید نشده است.'
        if not ajax:
            messages.success(request, result)
    AuditLog.objects.create(actor=request.user, action='intake_link_sent' if status == 'sent' else 'intake_link_failed', path=request.path,
        method=request.method, object_type='VisitAppointment', object_id=str(appointment_id),
        summary='ارسال دستی لینک فرم اولیه')
    if ajax:
        return JsonResponse({'ok': status != 'failed', 'status': status, 'message': result, 'error': result if status == 'failed' else ''},
                            status=502 if status == 'failed' else 200)
    return redirect(destination)


@login_required
@never_cache
@csrf_protect
@require_http_methods(['GET', 'POST'])
def reception_qr(request, pk):
    profile = getattr(request.user, 'profile', None)
    if not profile or not profile.is_active or profile.role != 'receptionist' or not profile.branch_id:
        raise PermissionDenied
    visits = VisitAppointment.objects.filter(branch_id=profile.branch_id, status='arrived',
        visit_mode='in_person', appointment_date=timezone.localdate())
    with transaction.atomic():
        appointment = get_object_or_404(visits.select_for_update(), pk=pk)
        invitation = IntakeInvitation.objects.select_for_update().filter(appointment=appointment).first()
        if invitation and invitation.completed_at:
            messages.info(request, 'فرم اولیهٔ این نوبت تکمیل شده است.')
            return redirect(reverse('dashboard') + '#today-appointments')
        if not invitation or invitation.expires_at <= timezone.now():
            if request.method != 'POST':
                return redirect(reverse('dashboard') + '#today-appointments')
            if invitation is None:
                invitation = IntakeInvitation(appointment=appointment)
            invitation.token_hash = _digest(secrets.token_urlsafe(32))
            invitation.expires_at = timezone.now() + timedelta(hours=24)
            invitation.sms_status = 'qr_ready'
            invitation.sent_at = invitation.sent_by = invitation.started_at = None
            invitation.save()
    if request.method == 'POST':
        return redirect('intake_reception_qr', pk=pk)
    private_link = settings.PUBLIC_BASE_URL + reverse('intake_public_form', args=[_repeat_token(invitation, previsit=True)])
    png = BytesIO()
    qrcode.make(private_link).save(png, format='PNG')
    return render(request, 'intake/reception_qr.html', {
        'appointment': appointment, 'qr_image': base64.b64encode(png.getvalue()).decode('ascii'),
    })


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
        'online': invitation.appointment.visit_mode == 'online',
    })


@never_cache
@ensure_csrf_cookie
@csrf_protect
@require_http_methods(['GET', 'HEAD', 'POST'])
def intake_form(request, token, questions=False):
    if not 32 <= len(token) <= 128:
        return _unavailable(request)
    invitations = IntakeInvitation.objects.select_related('appointment').filter(
        expires_at__gt=timezone.now(),
    ).exclude(appointment__status__in=('cancelled', 'no_show'))
    repeat = re.fullmatch(r'(previsit|desk)-r1\.([1-9][0-9]{0,17})\.[A-Za-z0-9_-]{43}', token)
    if repeat:
        invitation = invitations.filter(pk=int(repeat[2])).first()
        if invitation and not constant_time_compare(token, _repeat_token(invitation, repeat[1] == 'previsit')):
            return _unavailable(request)
    else:
        invitation = invitations.filter(token_hash=_digest(token)).first()
    if not invitation:
        return _unavailable(request)
    invitations = invitations.filter(pk=invitation.pk, token_hash=invitation.token_hash)
    if invitation.completed_at:
        return _confirmation(request, invitation)

    start_url = reverse('intake_questions', args=[token])
    if request.method != 'POST' and not questions:
        return render(request, 'intake/welcome.html', {
            'start_url': start_url, 'at_clinic': invitation.appointment.status == 'arrived',
            'online': invitation.appointment.visit_mode == 'online',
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
            lead = locked.appointment.lead
            if lead and lead.assigned_to_id:
                operator = EmployeeProfile.objects.filter(pk=lead.assigned_to_id, role='call_center',
                                                           is_active=True, user__is_active=True).first()
                if operator:
                    StaffNotification.objects.create(user_id=operator.user_id, title='فرم اولیه نوبت تکمیل شد',
                        message=f'فرم اطلاعات اولیه نوبت {locked.appointment_id} تکمیل شد.',
                        notification_type='appointment', related_date=locked.appointment.appointment_date)
    if questions:
        return redirect('intake_public_form', token=token)
    return _confirmation(request, locked)
