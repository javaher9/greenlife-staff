import re
from datetime import timedelta
from functools import wraps

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .models import InventoryLock

KEY = 'telephone_pin_access'
OWNER = 'drjavaherian'


def pin_enabled():
    return getattr(settings, 'TELEPHONE_PIN_ENABLED', False)


def eligible(user):
    from core.views import _is_executive_user
    return user.get_username() in (OWNER, 'admin') and _is_executive_user(user)


def protected(view):
    @never_cache
    @login_required
    @wraps(view)
    def guard(request, *args, **kwargs):
        if not eligible(request.user):
            raise PermissionDenied
        if not pin_enabled():
            return view(request, *args, **kwargs)
        uid, deadline = request.session.get(KEY, (None, 0))
        if uid != str(request.user.pk) or deadline <= timezone.now().timestamp():
            request.session.pop(KEY, None)
            request.session['phone_after_pin'] = request.resolver_match.url_name == 'inbound_desk'
            return redirect('telephone_pin')
        return view(request, *args, **kwargs)
    return guard


class Relock:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not pin_enabled():
            return
        if (request.resolver_match.url_name not in {
                'telephone_inventory', 'telephone_line_new', 'telephone_line_edit',
                'telephone_bill_new', 'telephone_bill_edit', 'telephone_pin', 'inbound_desk'}
                and (request.headers.get('Sec-Fetch-Dest') == 'document'
                     or 'text/html' in request.headers.get('Accept', '')
                     or request.resolver_match.url_name == 'phone_center')):
            request.session.pop(KEY, None)


@sensitive_post_parameters()
@never_cache
@login_required
@require_http_methods(['GET', 'POST'])
@csrf_protect
def unlock(request):
    if not eligible(request.user):
        raise PermissionDenied
    request.session.pop(KEY, None)
    if not pin_enabled():
        return redirect('telephone_inventory')
    owner = request.user.get_username() == OWNER
    error = ''
    if request.method == 'GET':
        setup = not InventoryLock.objects.filter(pk=1).exclude(digest='').exists()
    else:
        with transaction.atomic():
            lock, _ = InventoryLock.objects.select_for_update().get_or_create(pk=1)
            setup = not lock.digest
            now = timezone.now()
            pin = request.POST.get('password', '').translate(
                str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789'))
            if lock.blocked_until and lock.blocked_until > now:
                error = 'تعداد تلاش‌ها زیاد است. ۱۵ دقیقه بعد از آخرین خطا دوباره امتحان کنید.'
            elif setup and not owner:
                error = 'تنظیم اولیه فقط با حساب مالک امکان دارد.'
            elif not re.fullmatch('[0-9]{4}', pin):
                error = 'پین باید چهار رقم باشد.'
            else:
                if setup:
                    valid = (request.POST.get('mode') == 'setup'
                             and request.POST.get('password_confirm') == request.POST.get('password')
                             and request.user.check_password(request.POST.get('new_password', '')))
                else:
                    valid = request.POST.get('mode') == 'unlock' and check_password(pin, lock.digest)
                if valid:
                    if setup:
                        lock.digest = make_password(pin)
                    lock.failures = 0
                    lock.blocked_until = None
                    lock.save()
                    request.session.cycle_key()
                    request.session[KEY] = [str(request.user.pk), (now + timedelta(minutes=5)).timestamp()]
                    return redirect('inbound_desk' if request.session.pop('phone_after_pin', False) else 'telephone_inventory')
                lock.failures += 1
                error = 'اطلاعات واردشده صحیح نیست.'
                if lock.failures >= 5:
                    lock.failures = 0
                    lock.blocked_until = now + timedelta(minutes=15)
                    error = 'ورود برای ۱۵ دقیقه قفل شد.'
                lock.save()
    return render(request, 'core/telephone_pin.html', {
        'setup': setup, 'owner': owner, 'error': error,
    })
