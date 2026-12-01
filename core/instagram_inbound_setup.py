"""Executive-owned local binding for direct Meta webhook delivery."""
import re

from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect

from .instagram_views import INSTAGRAM_PAGE_SOURCES
from .models import InstagramIntegrationSettings, InstagramWebhookEvent
from .instagram_dm_leads import dm_proof_key


def secure_token_request(request):
    if settings.LAN_MODE:
        return False
    if request.is_secure():
        return True
    # Public TLS may terminate ahead of nginx. Require the browser's same-origin
    # metadata and secure session cookies on this deployment in that case.
    return (settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE
            and request.headers.get('Origin') in ('https://staff.greenlifeclinics.com', 'https://app.greenlifeclinics.com')
            and request.headers.get('Sec-Fetch-Site') == 'same-origin')


def last_inbound_message(account_id):
    if not account_id:
        return None
    return InstagramWebhookEvent.objects.filter(
        event_hash=dm_proof_key(account_id), status='processed'
    ).values_list('processed_at', flat=True).first()


def bind_inbound(request, config):
    """Store only the two identifiers supplied by the executive."""
    page = INSTAGRAM_PAGE_SOURCES.get(request.POST.get('page'))
    account_id = request.POST.get('instagram_user_id', '').strip()
    if not config.is_configured or not page or not re.fullmatch(r'[1-9][0-9]{5,29}', account_id):
        messages.error(request, 'تنظیمات برنامه، نام پیج و شناسه عددی حساب حرفه‌ای را بررسی کنید.')
    elif config.access_token_cipher or (config.instagram_user_id == account_id and config.username and
                                         config.username.casefold() != page.casefold()):
        messages.error(request, 'این شناسه از قبل به یک پیج مرتبط است. مشخصات حساب ذخیره‌شده تغییر نکرد.')
    else:
        changed = InstagramIntegrationSettings.objects.filter(
            pk=config.pk, access_token_cipher='', is_enabled=config.is_enabled,
            instagram_user_id=config.instagram_user_id, username=config.username
        ).update(instagram_user_id=account_id, username=page, updated_by=request.user, is_enabled=True)
        if changed:
            messages.success(request, 'مشخصات پیج ذخیره شد. دریافت اولین دایرکت امضاشده در همین صفحه مشخص می‌شود.')
        else:
            messages.error(request, 'تنظیمات پیج هم‌زمان تغییر کرد. وضعیت فعلی را بررسی کنید.')
    return redirect('instagram_settings')
