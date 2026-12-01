"""One-time, owner-operated Telegram registration from a browser with Bot API access."""
from django.conf import settings
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from .consultation_bot import webhook_secret
from .views import credential_admin_required


@never_cache
@credential_admin_required
@require_http_methods(['GET', 'POST'])
@csrf_protect
def setup(request):
    if not request.is_secure() or settings.LAN_MODE:
        return HttpResponseForbidden('از نشانی عمومی HTTPS استاف استفاده کنید.')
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
