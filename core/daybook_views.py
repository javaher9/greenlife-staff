"""Private dashboard. Do not mount outside the existing management gate."""
import hashlib
import json
import os
from datetime import date

from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .daybook import build_digest
from .jalali import format_jalali
from .models import ExecutiveDigest


def can_open(request):
    from .views import _is_executive_user
    profile = getattr(request.user, 'profile', None)
    return bool(_is_executive_user(request.user) and request.user.is_active
                and profile and profile.is_active and profile.role == 'admin'
                and not request.session.get('impersonator_user_id'))


def _insight(request, digest):
    """Optional second opinion. Only aggregate numeric features can leave Staff."""
    if request.POST.get('consent') != 'aggregate':
        raise PermissionDenied
    key = os.getenv('OPENAI_API_KEY', '').strip()
    if not key:
        return JsonResponse({'unavailable': True})
    branches = digest['branches']
    facts = dict(
        income_million_toman=[round(sum(b['income'][i] for b in branches), 4) for i in range(-7, 0)],
        leads=digest['leadTrend'][-7:], created_slots=digest['bookingTrend'][-7:],
        unassigned=digest['unassigned'], pending=sum(b['pending'] for b in branches),
        scheduled=sum(b['due'][-1] for b in branches),
        visited=sum(b['arrived'][-1] for b in branches),
        still_booked=sum(b['visits'].get('booked', 0) for b in branches),
        no_show=sum(b['visits'].get('no_show', 0) for b in branches),
    )
    text = json.dumps(facts, sort_keys=True)
    tag = 'daybook:analysis:' + hashlib.sha256(text.encode()).hexdigest()
    cached = cache.get(tag)
    if cached:
        return JsonResponse({'text': cached})
    if not cache.add(f'daybook:limit:{request.user.pk}', 1, 25):
        return JsonResponse({'busy': True}, status=429)
    try:
        from openai import OpenAI
        response = OpenAI(api_key=key, timeout=14, max_retries=0).responses.create(
            model=os.getenv('OPENAI_ANALYSIS_MODEL', 'gpt-4.1-mini'), store=False,
            input=('تحلیل مدیریتی فارسی در حداکثر سه جمله کوتاه بدون نشانه‌گذاری مارک‌داون. '
                   'روند هفت روز به ترتیب از قدیم به جدید است، روز آخر ممکن است ناقص باشد. '
                   'فقط یک نکته قابل اثبات و یک پیشنهاد قابل بررسی بگو. علت حدس نزن. '
                   'دریافتی به میلیون تومان است. تاریخ ایجاد نوبت با تاریخ مراجعه فرق دارد. '
                   'نرخ تبدیل نساز و رزرو باز را عدم مراجعه ندان. ' + text))
        answer = (response.output_text or '').strip()[:900]
        if answer:
            cache.set(tag, answer, 900)
            return JsonResponse({'text': answer})
    except Exception:
        pass  # Do not log request data, credentials or provider exceptions.
    return JsonResponse({'unavailable': True})


@never_cache
@require_http_methods(['GET', 'POST'])
def dashboard(request):
    if not can_open(request):
        raise PermissionDenied
    today = timezone.localdate()
    raw = request.GET.get('day') or today.isoformat()
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        raise Http404
    if not date(2000, 1, 1) <= day <= today:
        raise Http404
    night = request.GET.get('edition') == 'night'
    if night:
        try:
            digest = ExecutiveDigest.objects.get(day=day).payload
        except ExecutiveDigest.DoesNotExist:
            raise Http404
    else:
        digest = build_digest(day)
    if request.method == 'POST':
        return _insight(request, digest)
    context = dict(
        data={'date': format_jalali(today)}, digest=digest,
        mode='night' if night else ('live' if day == today else 'past'),
        today=today.isoformat(), ai_ready=bool(os.getenv('OPENAI_API_KEY', '').strip()),
        archive=[(d.isoformat(), format_jalali(d)) for d in
                 ExecutiveDigest.objects.order_by('-day').values_list('day', flat=True)[:90]],
    )
    if request.GET.get('format') == 'json':
        return JsonResponse({k: context[k] for k in ('digest', 'mode', 'archive')})
    return render(request, 'core/daybook.html', context)
