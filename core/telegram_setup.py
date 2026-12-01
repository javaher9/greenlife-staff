"""One-time, owner-operated Telegram registration from a browser with Bot API access."""
from django.conf import settings
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from .consultation_bot import webhook_secret
from .views import credential_admin_required


PUBLIC_ORIGIN = 'https://app.greenlifeclinics.com'
PUBLIC_ORIGINS = {PUBLIC_ORIGIN, 'https://staff.greenlifeclinics.com'}


def public_setup_url():
    return PUBLIC_ORIGIN + reverse('telegram_bot_setup')


@never_cache
@credential_admin_required
@require_http_methods(['GET', 'POST'])
@csrf_protect
def setup(request):
    host = request.get_host().lower()
    if settings.LAN_MODE or ('https://' + host) not in PUBLIC_ORIGINS:
        if request.method == 'GET':
            return redirect(public_setup_url())
        return HttpResponseForbidden()
    # On the public TLS terminator the last hop can be HTTP. The GET contains
    # no bot or webhook credentials. Secure session and CSRF cookies are
    # essential on this path when the proxy omits X-Forwarded-Proto.
    if not request.is_secure():
        if not (settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE):
            return HttpResponseForbidden()
        if request.method == 'POST' and (
            request.headers.get('Origin') not in PUBLIC_ORIGINS
            or request.headers.get('Sec-Fetch-Site') != 'same-origin'
        ):
            return HttpResponseForbidden()
    if request.method == 'POST':
        secret = webhook_secret()
        if not secret:
            return JsonResponse({'error': 'webhook_not_configured'}, status=503)
        response = JsonResponse({'secret': secret})
    else:
        response = render(request, 'core/telegram_setup.html')
    response.headers['Content-Security-Policy'] = (
        "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
        "connect-src 'self' https://api.telegram.org; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response
