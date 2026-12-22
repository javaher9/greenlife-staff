"""Dedicated least-privilege voice booking pilot. Disabled until separately enabled."""
import hashlib
import hmac
import json
import os
import uuid
from datetime import date, datetime, timedelta

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .appointment_views import _clinic_branches, _notify_branch_receptionists
from .forms import visit_appointment_time_choices
from .jalali import format_jalali
from .lead_ingest_views import _assign_lead, _normalize_valid_lead_phone
from .models import AuditLog, Branch, DuplicateLeadError, ReferralLead, ReferralProfile, VisitAppointment


def _reply(error, status):
    return JsonResponse({'ok': False, 'error': error}, status=status)


def _authorized(request):
    auth = request.headers.get('Authorization', '')
    expected = os.environ.get('VOICE_BOOKING_TOKEN_SHA256', '')
    if os.environ.get('VOICE_BOOKING_ENABLED') != '1' or not expected or not auth.startswith('Bearer '):
        return False
    return hmac.compare_digest(hashlib.sha256(auth[7:].encode()).hexdigest(), expected)


def _centers():
    # Explicit provisioned center IDs; no unknown center or automatic fallback.
    allowed = [int(x) for x in os.environ.get('VOICE_BOOKING_BRANCH_IDS', '').split(',') if x.strip().isdigit()]
    return _clinic_branches().filter(pk__in=allowed)


def _day(raw):
    try:
        day = date.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    today = timezone.localdate()
    return day if today <= day <= today + timedelta(days=30) else None


def _available(branch, day):
    if day.weekday() == 4:
        return []
    now = timezone.localtime()
    occupied = set(VisitAppointment.objects.filter(branch=branch, appointment_date=day)
                   .exclude(status__in=('cancelled', 'no_show')).values_list('appointment_time', flat=True))
    return [s for s, _ in visit_appointment_time_choices() if (t := datetime.strptime(s, '%H:%M').time()) not in occupied
            and (day != now.date() or t > now.time())]


def _actor():
    user, _ = User.objects.get_or_create(username='lead-voice-rose', defaults={'first_name':'رز', 'last_name':'دستیار صوتی', 'is_active':False})
    # Dedicated non-login identity, never repurpose a real account.
    if user.is_active or user.is_superuser or user.is_staff:
        raise ValidationError('voice actor misconfigured')
    if user.has_usable_password():
        user.set_unusable_password()
        user.save(update_fields=['password'])
    return user


def _referrer(actor):
    profile, _ = ReferralProfile.objects.get_or_create(user=actor, defaults={'referral_code':'GLVOICEROSE','is_active':False})
    return profile


def _booking_receipt(appointment):
    return {'id': appointment.pk, 'center': appointment.branch.name, 'date': appointment.appointment_date.isoformat(),
            'jalali': format_jalali(appointment.appointment_date, persian_digits=False), 'time': appointment.appointment_time.strftime('%H:%M')}


@require_GET
def voice_centers(request):
    if not _authorized(request):
        return _reply('unauthorized', 403)
    return JsonResponse({'ok':True,'centers':[{'id':b.pk,'name':b.name} for b in _centers()]}, json_dumps_params={'ensure_ascii':False})


@require_GET
def voice_slots(request):
    if not _authorized(request):
        return _reply('unauthorized', 403)
    day = _day(request.GET.get('date'))
    center = request.GET.get('center','')
    branch = _centers().filter(pk=int(center)).first() if center.isdecimal() else None
    if not branch or not day:
        return _reply('invalid_center_or_date',400)
    return JsonResponse({'ok':True,'center':branch.pk,'date':day.isoformat(),'jalali':format_jalali(day,persian_digits=False),'slots':_available(branch,day)})


@csrf_exempt
@require_POST
def voice_book(request):
    if not _authorized(request):
        return _reply('unauthorized',403)
    if len(request.body) > 8192:
        return _reply('invalid_payload',400)
    try:
        data=json.loads(request.body)
        if not isinstance(data,dict): raise ValueError()
        if set(data) != {'request_id','confirmed','consent','center','date','time','name','phone'}: raise ValueError()
        if data['confirmed'] is not True or data['consent'] is not True: return _reply('confirmation_required',400)
        key=str(uuid.UUID(str(data['request_id'])))
        if type(data['center']) is not int: raise ValueError()
        center=data['center']; day=_day(data['date']); slot=data['time']; name=data['name']; phone=data['phone']
        if not isinstance(name,str) or not 2 <= len(name.strip()) <= 140 or not isinstance(phone,str): raise ValueError()
        name=' '.join(name.split()); phone=_normalize_valid_lead_phone(phone)
        if not phone or not day or not isinstance(slot,str) or slot not in dict(visit_appointment_time_choices()): raise ValueError()
    except (ValueError,TypeError,KeyError,UnicodeDecodeError):
        return _reply('invalid_payload',400)
    # HMAC binds the idempotency key to the exact parameters without logging PII.
    fingerprint=hmac.new(settings.SECRET_KEY.encode(),json.dumps([center, day.isoformat(),slot,name,phone],ensure_ascii=False).encode(),hashlib.sha256).hexdigest()
    try:
        with transaction.atomic():
            if connection.vendor=='postgresql':
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_advisory_xact_lock(hashtext(%s)::bigint)', ['voice-booking:'+key])
            previous=AuditLog.objects.filter(action='voice_booking',object_type='voice_request',object_id=key).first()
            if previous:
                if not hmac.compare_digest(previous.metadata.get('fingerprint',''),fingerprint): return _reply('request_id_conflict',409)
                appointment=VisitAppointment.objects.filter(pk=previous.metadata.get('appointment_id'),status='booked',branch__in=_centers()).first()
                if not appointment: return _reply('manual_review_required',409)
                return JsonResponse({'ok':True,'appointment':_booking_receipt(appointment),'replayed':True})
            if not _centers().filter(pk=center).exists(): return _reply('invalid_center_or_date',400)
            branch=Branch.objects.select_for_update().get(pk=center)
            if slot not in _available(branch,day): return _reply('slot_unavailable',409)
            existing=ReferralLead.recent_duplicate_for_phone(phone)
            if existing:
                # Shared family phone / conflicting names: never disclose or overwrite another patient.
                if ' '.join(existing.full_name.split()) != name: return _reply('manual_review_required',409)
                lead=ReferralLead.objects.select_for_update().get(pk=existing.pk)
                if lead.appointments.filter(status='booked',appointment_date__gte=timezone.localdate()).exists(): return _reply('manual_review_required',409)
            else:
                actor=_actor()
                lead=ReferralLead.objects.create(referrer=_referrer(actor),full_name=name,phone=phone,interested_service='مشاوره مدیریت وزن',source='panel',notes='[channel:voice] رز | درخواست نوبت حضوری',created_by=actor)
                _assign_lead(lead,'دستیار صوتی')
            actor=_actor()
            # Preserve previous ownership. A new voice booking is credited to its assigned human, if present; actor remains AI.
            if not lead.first_appointment_by_id and lead.assigned_to_id:
                ReferralLead.objects.filter(pk=lead.pk,first_appointment_by__isnull=True).update(first_appointment_by_id=lead.assigned_to.user_id)
            appointment=VisitAppointment.objects.create(lead=lead,branch=branch,full_name=name,phone=phone,service='مشاوره مدیریت وزن',appointment_date=day,appointment_time=datetime.strptime(slot,'%H:%M').time(),source='call_center',created_by=actor,notes='ثبت با دستیار صوتی رز؛ پس از تأیید مخاطب')
            if lead.status in ('new','contacted','appointment'):
                lead.status='appointment'; lead.contact_result='appointment'; lead.next_follow_up=None
                lead.save(update_fields=['status','contact_result','next_follow_up','updated_at'])
            _notify_branch_receptionists(appointment)
            AuditLog.objects.create(actor=actor,action='voice_booking',path='/api/voice-booking/book/',method='POST',object_type='voice_request',object_id=key,metadata={'appointment_id':appointment.pk,'fingerprint':fingerprint})
            # No outbound SMS in the pilot; separate operational approval is needed before enabling external delivery.
            return JsonResponse({'ok':True,'appointment':_booking_receipt(appointment)},status=201)
    except (DuplicateLeadError,IntegrityError,ValidationError):
        return _reply('manual_review_or_conflict',409)
