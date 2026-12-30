import json
import os
import re
from zoneinfo import ZoneInfo

from django import forms
from django.contrib import messages
from django.db import transaction
from django.http import HttpResponseBadRequest
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_http_methods, require_POST

from core.models import Attendance, EmployeeProfile, ReferralLead, DuplicateLeadError, normalize_lead_phone
from core.phone_ingestion import authorized_feeder, opaque_call_id, phone_ingest_token
from core.phone_lock.gate import protected
from .models import Policy, Callback

REMOTE = [('گندم', 'نیاوران'), ('ارغوان', 'پونک'), ('لاله', 'دورکار')]
DEFAULTS = [dict(name=n, site=s, enabled=False) for n, s in REMOTE]
TEHRAN = ZoneInfo('Asia/Tehran')


class Row(forms.Form):
    employee = forms.TypedChoiceField(coerce=int, required=False, empty_value=None)

    def __init__(self, *args, employees=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['employee'].choices = [('', 'انتخاب حساب حضور و غیاب'), *employees]

    name = forms.CharField(max_length=60)
    site = forms.CharField(max_length=40)
    extension = forms.RegexField(r'\A1[0-9]{2,5}\Z', required=False)
    backup = forms.BooleanField(required=False)
    enabled = forms.BooleanField(required=False)

    def clean(self):
        data = super().clean()
        if data.get('enabled') and not (data.get('employee') and data.get('extension')):
            raise forms.ValidationError('برای روشن کردن، حساب پرسنلی و شماره داخلی لازم است.')
        return data


Rows = forms.formset_factory(Row, extra=0, can_delete=True, max_num=100, validate_max=True)


def active(policy, now, *, reachable=None):
    local = now.astimezone(TEHRAN)
    if policy.closed:
        return []
    scheduled = [
        r for r in policy.rows if r.get('enabled') and r.get('employee')
        and r.get('extension')
    ]
    present = set(Attendance.objects.filter(
        user_id__in=[r['employee'] for r in scheduled],
        user__is_active=True, user__profile__is_active=True,
        date=local.date(), status__in=('present', 'late'),
        check_in__gte=local.replace(hour=0, minute=0, second=0, microsecond=0),
        check_in__lte=now, check_out__isnull=True, break_started_at__isnull=True,
    ).order_by().values_list('user_id', flat=True))
    available = [r for r in scheduled if r['employee'] in present]
    primary = [r['extension'] for r in available if not r.get('backup')]
    if primary:
        return primary
    # The desk shows eligibility. Live routes require PBX confirmation.
    return [r['extension'] for r in available if r.get('backup')
            and (reachable is None or r['extension'] in reachable)]


@protected
@csrf_protect
@require_http_methods(['GET', 'POST'])
def desk(request):
    p = Policy.objects.filter(pk=1).first() or Policy(pk=1, rows=DEFAULTS)
    post = request.POST if request.method == 'POST' else None
    if post is not None and post.get('done'):
        try:
            key = opaque_call_id(post['done'])
        except ValueError:
            return HttpResponseBadRequest()
        Callback.objects.filter(pk=key).update(resolved=True)
        return redirect('inbound_desk')
    if post is not None:
        post = post.copy()
        for key in post:
            if key.endswith('-extension'):
                post[key] = post[key].translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789'))
    employees = [
        (e.user_id, f'{e.user.get_full_name()} ({e.user.username})')
        for e in EmployeeProfile.objects.select_related('user').filter(
            is_active=True, user__is_active=True
        ).exclude(role__in=['referrer', 'scan_station']).order_by('user__last_name')
    ]
    rows = Rows(post, initial=p.rows, form_kwargs={'employees': employees})
    error = ''
    if post is not None and rows.is_valid():
        values = [d for d in rows.cleaned_data if d and not d.pop('DELETE', False)]
        numbers = [d['extension'] for d in values if d['extension']]
        people = [d['employee'] for d in values if d['enabled']]
        if sum(d['backup'] for d in values) > 1:
            error = 'فقط یک داخلی را برای پشتیبانی کلید ۱ انتخاب کنید.'
        elif len(set(people)) != len(people):
            error = 'برای هر حساب فقط یک داخلی را روشن کنید.'
        elif len(set(numbers)) != len(numbers):
            error = 'شماره داخلی تکراری است.'
        elif post.get('form-INITIAL_FORMS') != str(len(p.rows)) or len(rows) < len(p.rows):
            error = 'فهرست تغییر کرده است. صفحه را دوباره باز کنید.'
        else:
            with transaction.atomic():
                locked, _ = Policy.objects.select_for_update().get_or_create(pk=1)
                if str(locked.revision) != post.get('revision'):
                    return render(request, 'inbound/conflict.html', status=409)
                locked.rows = values
                locked.closed = 'closed' in post
                locked.callbacks = 'callbacks' in post
                locked.editor_id = request.user.pk
                locked.revision += 1
                locked.save()
            messages.success(request, 'برنامه در استاف ذخیره شد.')
            return redirect('inbound_desk')
    return render(request, 'inbound/desk.html', dict(
        rows=rows, policy=p, error=error, current=active(p, timezone.now()),
        pending=Callback.objects.filter(resolved=False).order_by('created')[:100],
        closed=p.closed if post is None else 'closed' in post,
        callbacks=p.callbacks if post is None else 'callbacks' in post,
        revision=p.revision if post is None else post.get('revision')))


@csrf_exempt
@never_cache
@require_POST
def feeder(request):
    token = phone_ingest_token('SHATEL_ROUTING_TOKEN')
    if not authorized_feeder(request, token):
        return JsonResponse({}, status=401)
    if request.content_type != 'application/json' or len(request.body) > 2048:
        return JsonResponse({}, status=400)
    p = Policy.objects.filter(pk=1).first()
    if not p:
        return JsonResponse({}, status=503)
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict) or data.get('line') != '02191002000':
            raise ValueError
        if data.get('action') == 'route':
            # PBX sends currently reachable extension IDs as strings for key 1.
            reachable = data.get('reachable', [])
            if not isinstance(reachable, list) or not all(isinstance(n, str) for n in reachable):
                raise ValueError
            numbers = active(p, timezone.now(), reachable=reachable)
            return JsonResponse(dict(extensions=numbers, callbacks=p.callbacks,
                                     prompt='ring' if numbers else 'closed', revision=p.revision))
        if data.get('action') != 'callback' or data.get('confirmed') is not True:
            raise ValueError
        call = opaque_call_id(data.get('call_id'))
        phone = data.get('phone')
        if not isinstance(phone, str) or not re.fullmatch(r'(?:0|\+?98|0098)[1-9][0-9]{9}', phone):
            raise ValueError
        phone = normalize_lead_phone('0' + phone[-10:])
    except (ValueError, TypeError):
        return JsonResponse({}, status=400)
    if not p.callbacks:
        return JsonResponse({}, status=403)
    with transaction.atomic():
        item, _ = Callback.objects.get_or_create(call_id=call, defaults={'phone':phone})
        item = Callback.objects.select_for_update().get(pk=call)
        if item.phone != phone:
            return JsonResponse({}, status=409)
        ref = os.getenv('SHATEL_REFERRER_ID', '')
        if not item.lead_id and not item.resolved and re.fullmatch('[1-9][0-9]{0,17}', ref) and phone.startswith('09'):
            lead = ReferralLead.recent_duplicate_for_phone(phone)
            if not lead:
                try:
                    with transaction.atomic():
                        lead = ReferralLead.objects.create(
                            referrer_id=int(ref), phone=phone, full_name='درخواست تماس شاتل',
                            source='panel', notes='درخواست تماس مجدد از ۰۲۱۹۱۰۰۲۰۰۰')
                except DuplicateLeadError as exc:
                    lead = exc.existing_lead
            if lead:
                item.lead_id = lead.pk
                item.save(update_fields=['lead_id'])
    return JsonResponse({'saved':True, 'linked':bool(item.lead_id)})
