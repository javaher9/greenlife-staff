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
from .group_fallback import (current_fallback, fallback_options, apply_group_fallback,
                             validate_owner_extensions, row_work_mode, remote_mode_after,
                             revision_matches, inbound_work_mode_allowed)

REMOTE = [('گندم', 'نیاوران'), ('ارغوان', 'پونک'), ('لاله', 'دورکار')]
DEFAULTS = [dict(name=n, site=s, enabled=False) for n, s in REMOTE]
TEHRAN = ZoneInfo('Asia/Tehran')


class Row(forms.Form):
    employee = forms.TypedChoiceField(coerce=int, required=False, empty_value=None)

    def __init__(self, *args, employees=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['employee'].choices = [('', 'انتخاب حساب حضور و غیاب'), *employees]

    name = forms.CharField(max_length=60)
    # Geographic association comes only from server-owned initial metadata.
    # No visible site control and forged POST values cannot change it.
    site = forms.CharField(max_length=40, required=False, disabled=True, initial='نامشخص')
    remote = forms.BooleanField(required=False)
    extension = forms.RegexField(r'\A1[0-9]{2,5}\Z', required=False)
    backup = forms.BooleanField(required=False)
    enabled = forms.BooleanField(required=False)

    def clean(self):
        data = super().clean()
        if data.get('enabled') and not (data.get('employee') and data.get('extension')):
            raise forms.ValidationError('برای روشن کردن، حساب پرسنلی و شماره داخلی لازم است.')
        return data


Rows = forms.formset_factory(Row, extra=0, can_delete=True, max_num=100, validate_max=True)


class OwnerRow(forms.Form):
    extension = forms.RegexField(r'\A1[0-9]{2,5}\Z')


OwnerRows = forms.formset_factory(OwnerRow, extra=0, can_delete=True, max_num=20, validate_max=True)



def active(policy, now, *, reachable=None):
    local = now.astimezone(TEHRAN)
    if policy.closed:
        return []
    scheduled = [
        r for r in policy.rows if r.get('enabled') and r.get('employee')
        and r.get('extension') and inbound_work_mode_allowed(r)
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
    owner_post = post is not None and post.get('action') == 'save_owner_extensions'
    owner_rows = OwnerRows(post if owner_post else None, prefix='owner',
                           initial=[{'extension': ext} for ext in p.owner_extensions])
    owner_error = ''
    if owner_post:
        if not revision_matches(p.revision, p.revision, post.get('owner_revision')):
            return render(request, 'inbound/conflict.html', status=409)
        if owner_rows.is_valid():
            owner_values = [d['extension'] for d in owner_rows.cleaned_data if d and not d.get('DELETE')]
            if post.get('owner-INITIAL_FORMS') != str(len(p.owner_extensions)) or len(owner_rows) < len(p.owner_extensions):
                owner_error = 'فهرست داخلی‌های شخصی تغییر کرده است. صفحه را دوباره باز کنید.'
            else:
                with transaction.atomic():
                    locked, _ = Policy.objects.select_for_update().get_or_create(pk=1, defaults={'rows': p.rows})
                    if (not revision_matches(p.revision, locked.revision, post.get('owner_revision'))
                            or locked.rows != p.rows or locked.owner_extensions != p.owner_extensions
                            or post.get('owner-INITIAL_FORMS') != str(len(locked.owner_extensions))):
                        return render(request, 'inbound/conflict.html', status=409)
                    try:
                        owner_values = validate_owner_extensions(owner_values, [r.get('extension') for r in locked.rows])
                    except ValueError as exc:
                        owner_error = str(exc)
                    else:
                        locked.owner_extensions = owner_values
                        locked.editor_id = request.user.pk
                        locked.revision += 1
                        locked.save(update_fields=['owner_extensions', 'editor_id', 'revision'])
                if not owner_error:
                    messages.success(request, 'داخلی‌های شخصی ذخیره شد؛ هیچ مسیر تماسی فعال نشد.')
                    return redirect('inbound_desk')
        # The call-center form remains unbound; owner metadata is a distinct action.
        post = None
    employees = [
        (e.user_id, f'{e.user.get_full_name()} ({e.user.username})')
        for e in EmployeeProfile.objects.select_related('user').filter(
            is_active=True, user__is_active=True
        ).exclude(role__in=['referrer', 'scan_station']).order_by('user__last_name')
    ]
    if post is not None and not revision_matches(p.revision, p.revision, post.get('revision')):
        return render(request, 'inbound/conflict.html', status=409)
    initial_rows = [dict(r, remote=row_work_mode(r) == 'remote') for r in p.rows]
    rows = Rows(post, initial=initial_rows, form_kwargs={'employees': employees})
    error = ''
    eligible_ids = {pk for pk, _ in employees}
    group_options = fallback_options(p.rows, eligible_ids)
    try:
        group_selected = current_fallback(p.rows)
    except ValueError as exc:
        group_selected = ''
        error = str(exc)
    if post is not None and post.get('call_center_fallback') in {ext for ext, _ in group_options} | {''}:
        group_selected = post.get('call_center_fallback')
    if post is not None and rows.is_valid() and not error:
        values = []
        for i, d in enumerate(rows.cleaned_data):
            if d and not d.get('DELETE'):
                previous = p.rows[i] if i < len(p.rows) else {}
                value = {k: v for k, v in d.items() if k not in ('DELETE', 'remote')}
                value['work_mode'] = remote_mode_after(previous, d.get('remote'))
                values.append(value)
        numbers = [d['extension'] for d in values if d['extension']]
        people = [d['employee'] for d in values if d['enabled']]
        try:
            values = apply_group_fallback(p.rows, values, post.get('call_center_fallback'), eligible_ids)
            validate_owner_extensions(p.owner_extensions, numbers)
        except ValueError as exc:
            error = str(exc)
        if error:
            pass
        elif len(set(people)) != len(people):
            error = 'برای هر حساب فقط یک داخلی را روشن کنید.'
        elif len(set(numbers)) != len(numbers):
            error = 'شماره داخلی تکراری است.'
        elif post.get('form-INITIAL_FORMS') != str(len(p.rows)) or len(rows) < len(p.rows):
            error = 'فهرست تغییر کرده است. صفحه را دوباره باز کنید.'
        else:
            with transaction.atomic():
                locked, _ = Policy.objects.select_for_update().get_or_create(pk=1, defaults={'rows': p.rows})
                if (not revision_matches(p.revision, locked.revision, post.get('revision'))
                        or locked.rows != p.rows or locked.owner_extensions != p.owner_extensions
                        or post.get('form-INITIAL_FORMS') != str(len(locked.rows))):
                    return render(request, 'inbound/conflict.html', status=409)
                try:
                    locked_values = apply_group_fallback(locked.rows, values, post.get('call_center_fallback'), eligible_ids)
                    validate_owner_extensions(locked.owner_extensions, numbers)
                except ValueError as exc:
                    error = str(exc)
                else:
                    locked.rows = locked_values
                    locked.closed = 'closed' in post
                    locked.callbacks = 'callbacks' in post
                    locked.editor_id = request.user.pk
                    locked.revision += 1
                    locked.save()
            if not error:
                messages.success(request, 'برنامه در استاف ذخیره شد.')
                return redirect('inbound_desk')
    return render(request, 'inbound/desk.html', dict(
        rows=rows, policy=p, error=error, current=active(p, timezone.now()),
        fallback_options=group_options, fallback_selected=group_selected,
        owner_rows=owner_rows, owner_error=owner_error, owner_revision=p.revision,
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
