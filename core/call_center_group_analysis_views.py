"""Manually requested country-scoped AI commentary; never sends lead data."""
import json
import os
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST
from openai import APIError, OpenAI

from .call_center_group_reporting import build_group_report, can_view_group_collections
from .models import AuditLog
from .referral_views import _can_manage_call_center_groups


ACTION = 'group_ai_attempt'
MAX_GROUPS = 15
MAX_PER_DAY = 8
COUNT_FIELDS = ('lead_count', 'contacted_count', 'waiting_count', 'booked_count', 'overdue_count')
PULSE_FIELDS = ('new_leads', 'bookings', 'contacts')
ERRORS = {
    'not_configured': 'تحلیل عمیق هنوز راه‌اندازی نشده است. تحلیل معمول گروه‌ها در همین صفحه در دسترس است.',
    'insufficient_credit': 'اعتبار یا سهمیهٔ سرویس تحلیل کافی نیست. در صورت نیاز می‌توانید حساب API را شارژ کنید یا سهمیه را بررسی کنید. هیچ خریدی به‌صورت خودکار انجام نمی‌شود.',
    'rate_limited': 'سقف درخواست تحلیل رسیده است. کمی بعد دوباره امتحان کنید.',
    'unavailable': 'تحلیل عمیق موقتاً در دسترس نیست. تحلیل معمول گروه‌ها همچنان فعال است.',
    'insufficient_data': 'برای تحلیل عمیق هنوز دادهٔ تجمیعی کافی در ایران در دسترس نیست.',
}


def _count(value):
    # Small cells do not leave Staff. Zero is meaningful; None means unavailable
    # or deliberately suppressed. No labels, records, identifiers or money.
    if type(value) is int and (value == 0 or 5 <= value <= 100_000_000):
        return value
    return None


def _payload(report):
    groups = []
    for idx, row in enumerate(report['groups'][:MAX_GROUPS], 1):
        counts = {field: _count(getattr(row, field, None)) for field in COUNT_FIELDS}
        if counts['lead_count'] is not None and counts['lead_count'] > 0:
            groups.append({'display_position': idx, **counts})
    return {
        'scope': 'IR',
        'groups': groups,
        'pulse': {field: _count(report['workspace_pulse'].get(field)) for field in PULSE_FIELDS},
    }


def _reserve_attempt(user, path):
    # A same-actor database lock serializes rate checks across web workers.
    # Do not hold the lock during the network call.
    now = timezone.now()
    with transaction.atomic():
        get_user_model().objects.select_for_update().only('pk').get(pk=user.pk)
        attempts = AuditLog.objects.filter(
            action=ACTION, actor=user, created_at__gte=now-timedelta(days=1),
        )
        if attempts.filter(created_at__gte=now-timedelta(minutes=1)).exists():
            return False
        if attempts.count() >= MAX_PER_DAY:
            return False
        AuditLog.objects.create(actor=user, action=ACTION, path=path, method='POST')
        return True


def _error(status, http_status):
    return JsonResponse({'status': status, 'message': ERRORS[status]}, status=http_status)


@never_cache
@require_POST
@csrf_protect
def call_center_group_ai_analysis(request):
    user = request.user
    if not (
        _can_manage_call_center_groups(user)
        and can_view_group_collections(user)
        and getattr(request, 'country_scope_code', '') == 'IR'
    ):
        raise PermissionDenied
    key = os.getenv('OPENAI_API_KEY', '').strip()
    if (
        os.getenv('CALL_CENTER_GROUP_AI_ENABLED', '').strip().lower() not in {'1', 'true'}
        or not key
    ):
        return _error('not_configured', 503)
    report = _payload(build_group_report(show_collections=False, iran_only=True))
    if not report['groups'] and not any(report['pulse'].values()):
        return _error('insufficient_data', 422)
    if not _reserve_attempt(user, request.path):
        return _error('rate_limited', 429)
    try:
        response = OpenAI(api_key=key, timeout=20, max_retries=0).responses.create(
            model=os.getenv('OPENAI_ANALYSIS_MODEL', '').strip() or 'gpt-4.1-mini',
            input=(
                'تو تحلیلگر عملیاتی هستی. فقط از داده تجمیعی زیر استفاده کن. '
                'مقدار خالی به معنی داده ناموجود یا کم‌تعداد است، نه صفر. '
                'در حداکثر پنج جمله فارسی یک الگوی مهم، یک اولویت تماس و یک گام عملی پیشنهاد بده. '
                'گروه‌ها را فقط با شماره موقعیت نمایش صدا بزن؛ نام یا عدد نساز. '
                + json.dumps(report, sort_keys=True)
            ),
            max_output_tokens=450,
            store=False,
        )
        answer = (response.output_text or '').strip()
        if not answer:
            return _error('unavailable', 503)
    except APIError as exc:
        if getattr(exc, 'code', None) in {'insufficient_quota', 'billing_hard_limit_reached'}:
            return _error('insufficient_credit', 402)
        if getattr(exc, 'status_code', None) == 429:
            return _error('rate_limited', 429)
        return _error('unavailable', 503)
    return JsonResponse({'status': 'ok', 'analysis': answer[:2500]})
