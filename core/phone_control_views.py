"""Advanced phone-center control and private live supervision API."""
import json
from datetime import date

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, RequestDataTooBig
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from .phone_call_metrics import metric_report
from .phone_center_views import can_access_phone_center
from .phone_ratings import rating_report
from .staff_date_filters import date_filter
from .staff_dates import format_staff_date
from .phone_supervision import SupervisionError, start_supervision, supervision_snapshot


@login_required
@require_safe
@never_cache
def phone_control(request):
    if not can_access_phone_center(request.user):
        raise PermissionDenied
    # Phone rating and call metric reports are explicitly Tehran-day reports.
    # Keep start/end ISO links and existing report validators unchanged.
    localized = 'start_local' in request.GET or 'end_local' in request.GET
    params = request.GET.copy()
    local_error = ''
    if localized:
        start = date_filter(request, 'start', 'IR')
        end = date_filter(request, 'end', 'IR')
        local_error = start.error or end.error
        if not local_error and (start.value is None or end.value is None):
            local_error = 'تاریخ شروع و پایان شمسی را کامل کنید.'
        if not local_error:
            params['start'], params['end'] = start.iso, end.iso
        else:
            # Never silently reuse a hidden previous ISO filter on malformed local input.
            params.pop('start',None); params.pop('end',None)
    ratings = rating_report(params)
    if localized and not local_error:
        local_error = ratings['error']
    if local_error:
        # The existing report may return its default date range on invalid input.
        # Do not present fallback aggregates as the user's requested local report.
        ratings = {**ratings, 'error': local_error, 'count': 0, 'average': None,
                   'daily': [], 'distribution': [], 'by_operator': []}
        metrics = {}
    else:
        metrics = metric_report(ratings['start'], ratings['end'])
        metrics['peak'] = max((day['count'] for day in metrics['daily']), default=1) or 1
    start_text = request.GET.get('start_local','') if local_error else format_staff_date(date.fromisoformat(ratings['start']),'IR')
    end_text = request.GET.get('end_local','') if local_error else format_staff_date(date.fromisoformat(ratings['end']),'IR')
    return render(request, 'core/phone_control.html', {'ratings': ratings, 'metrics': metrics,
        'rating_start_local': start_text, 'rating_end_local': end_text, 'rating_local_error': local_error})


@login_required
@require_http_methods(['GET', 'POST'])
@csrf_protect
@never_cache
def phone_control_live(request):
    if not can_access_phone_center(request.user):
        raise PermissionDenied
    if request.method == 'GET':
        return JsonResponse(supervision_snapshot(request.user))

    if request.content_type != 'application/json':
        return JsonResponse({'message': 'درخواست باید JSON باشد.'}, status=415)
    try:
        if len(request.body) > 2048:
            raise RequestDataTooBig
        data = json.loads(request.body)
    except RequestDataTooBig:
        return JsonResponse({'message': 'درخواست بیش از اندازه بزرگ است.'}, status=413)
    except ValueError:
        return JsonResponse({'message': 'درخواست معتبر نیست.'}, status=400)
    if not isinstance(data, dict) or set(data) != {'call_id', 'mode'}:
        return JsonResponse({'message': 'تماس و نوع ورود را مشخص کنید.'}, status=400)
    try:
        response = start_supervision(request.user, data['call_id'], data['mode'])
    except SupervisionError as exc:
        return JsonResponse({'message': exc.message, 'code': exc.code}, status=exc.status)
    return JsonResponse(response, status=202)
