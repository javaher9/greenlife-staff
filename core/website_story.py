"""Public website journal intake, isolated from authenticated Staff sessions."""
import hashlib
import json

from django import forms
from django.core.cache import cache
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.utils.cache import patch_vary_headers
from django.utils.crypto import salted_hmac
from django.views.decorators.csrf import csrf_exempt

from .lead_ingest_views import _honeypot_triggered, _normalize_valid_lead_phone, _source_profile
from .lead_routing import assign_external_lead
from .models import DuplicateLeadError, ReferralLead


PREVIEW_ORIGIN = 'https://greenlife-contact-atelier.javaher9.chatgpt.site'
SOURCE_PAGES = {
    PREVIEW_ORIGIN: PREVIEW_ORIGIN + '/sketch.html',
    'https://greenlifeclinics.com': 'https://greenlifeclinics.com/contact-us/',
    'https://www.greenlifeclinics.com': 'https://www.greenlifeclinics.com/contact-us/',
}
SOURCE_TITLE = 'گرین‌لایف وب‌سایت — از خودت بگو'
BODY_LIMIT = 48 * 1024
WINDOW_SECONDS = 60
MAX_ATTEMPTS = 30


class StoryForm(forms.Form):
    full_name = forms.CharField(max_length=140)
    phone = forms.CharField(max_length=30)
    message = forms.CharField(max_length=2500)
    idempotency_key = forms.UUIDField(required=False)

    def clean_phone(self):
        phone = _normalize_valid_lead_phone(self.cleaned_data['phone'])
        if not phone:
            raise forms.ValidationError('شماره موبایل معتبر وارد کنید.')
        return phone


def _rate_limited(request):
    # Keep a conservative per-peer limit: the public nginx proxy can be shared
    # by visitors. Never trust caller-supplied forwarded addresses. With the
    # default local-memory cache this is per worker, not a distributed ban.
    # A public origin allowlist is a browser CORS policy, not authentication.
    address = request.META.get('REMOTE_ADDR') or 'unknown'
    key = 'website-story:' + hashlib.sha256(address.encode()).hexdigest()
    if cache.add(key, 1, timeout=WINDOW_SECONDS):
        return False
    try:
        return cache.incr(key) > MAX_ATTEMPTS
    except ValueError:
        # The fixed window expired between the add and increment.
        cache.add(key, 1, timeout=WINDOW_SECONDS)
        return False


def _store_story(values, source_page):
    note = values['message']
    receipt = ''
    if values['idempotency_key']:
        identity = [str(values['idempotency_key']), values['phone'], values['full_name'], note, source_page]
        digest = salted_hmac('website-story-receipt', json.dumps(identity), algorithm='sha256').hexdigest()
        receipt = f'[story-receipt:{digest}]'
    notes = '\n'.join(item for item in (SOURCE_TITLE, receipt, note) if item)
    try:
        with transaction.atomic():
            lead = ReferralLead.objects.create(
                referrer=_source_profile('website'), full_name=values['full_name'], phone=values['phone'],
                source='link', source_url=source_page, interested_service=SOURCE_TITLE, notes=notes,
                initial_description=SOURCE_TITLE + '\n' + note, status='new',
            )
            assign_external_lead(lead, 'website')
    except DuplicateLeadError as error:
        previous = error.existing_lead
        if receipt and previous and previous.interested_service == SOURCE_TITLE and previous.notes.splitlines()[1:2] == [receipt]:
            return {'ok': True, 'saved': True, 'replayed': True}, 200
        return {'ok': False, 'saved': False, 'error': 'recent_duplicate'}, 409
    return {'ok': True, 'saved': True}, 201


@csrf_exempt
def website_story(request):
    # This anonymous route has no session privileges and requires an allowlisted
    # Origin plus JSON (and therefore a cross-origin browser preflight).
    origin = request.headers.get('Origin', '')

    def reply(payload, status):
        response = HttpResponse(status=204) if status == 204 else JsonResponse(payload, status=status)
        response['Cache-Control'] = 'no-store'
        patch_vary_headers(response, ('Origin',))
        if origin in SOURCE_PAGES:
            response['Access-Control-Allow-Origin'] = origin
            response['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
            response['Access-Control-Allow-Headers'] = 'Content-Type'
        if status == 405:
            response['Allow'] = 'GET, POST, OPTIONS'
        if status == 429:
            response['Retry-After'] = str(WINDOW_SECONDS)
        return response

    def reject(code, status):
        return reply({'ok': False, 'saved': False, 'error': code}, status)

    if request.method == 'GET' and (not origin or origin in SOURCE_PAGES):
        return reply({'kind': 'greenlife-story-lead', 'ready': True}, 200)
    if origin not in SOURCE_PAGES:
        return reject('origin_not_allowed', 403)
    if request.method == 'OPTIONS':
        return reply({}, 204)
    if request.method != 'POST':
        return reject('method_not_allowed', 405)
    if _rate_limited(request):
        return reject('rate_limited', 429)
    if request.content_type != 'application/json':
        return reject('json_required', 415)
    body = request.read(BODY_LIMIT + 1)
    if len(body) > BODY_LIMIT:
        return reject('request_too_large', 413)
    try:
        data = json.loads(body.decode('utf-8'))
    except (ValueError, RecursionError):
        return reject('invalid_json', 400)
    if not isinstance(data, dict) or _honeypot_triggered(data):
        return reject('invalid_request', 400)
    form = StoryForm(data)
    for field in form.fields:
        value = data.get(field, '')
        if not isinstance(value, str) or any(0xD800 <= ord(char) <= 0xDFFF for char in value):
            return reject('invalid_fields', 400)
    if not form.is_valid():
        return reply({'ok': False, 'saved': False, 'error': 'invalid_fields', 'fields': list(form.errors)}, 400)
    payload, status = _store_story(form.cleaned_data, SOURCE_PAGES[origin])
    return reply(payload, status)
