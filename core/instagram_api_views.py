import hashlib
import hmac
import http.client
import json
import os
import secrets
from datetime import timedelta
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core import signing
from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from .instagram_inbound_setup import INSTAGRAM_PAGE_SOURCES, bind_inbound, last_inbound_message, secure_token_request
from .credential_security import decrypt_secret, encrypt_secret
from .models import InstagramIntegrationSettings, InstagramWebhookEvent
from .instagram_dm_leads import process_dm_delivery
from .views import _is_executive_user


# OAuth proxy rewrite guard deployed with squashed base.
INSTAGRAM_OAUTH_URL='https://www.instagram.com/oauth/authorize'
INSTAGRAM_TOKEN_URL='https://api.instagram.com/oauth/access_token'
INSTAGRAM_GRAPH_BASE='https://graph.instagram.com'
INSTAGRAM_BRIDGE_BASE='https://instagram-bridge-v2-production.up.railway.app'
INSTAGRAM_SCOPES=(
    'instagram_business_basic',
    'instagram_business_manage_messages',
    'instagram_business_manage_comments',
)


def _executive_required(view):
    @login_required(login_url='/login/')
    def wrapper(request,*args,**kwargs):
        if not (request.user.is_superuser or _is_executive_user(request.user)):
            raise PermissionDenied('دسترسی تنظیمات Instagram مجاز نیست.')
        return view(request,*args,**kwargs)
    return wrapper


def _public_base_url(request):
    configured=(getattr(settings,'PUBLIC_BASE_URL','') or '').strip().rstrip('/')
    if configured:
        return configured
    return 'https://staff.greenlifeclinics.com'


def _redirect_uri(request):
    return _public_base_url(request)+reverse('instagram_oauth_callback')


def _webhook_uri(request):
    return _public_base_url(request)+reverse('instagram_webhook')


def _issue_oauth_state(request, route='bridge'):
    # Use a signed, time-limited state so OAuth validation does not depend on
    # the browser preserving the Django session cookie across Instagram.
    payload={
        'nonce':secrets.token_urlsafe(24),
        'route':route,
        'uid':request.user.pk if getattr(request,'user',None) and request.user.is_authenticated else None,
    }
    return signing.dumps(payload,salt='instagram-oauth-state',compress=True)


def _consume_oauth_state(request, supplied):
    supplied=str(supplied or '')
    if not supplied:
        return False
    try:
        payload=signing.loads(supplied,salt='instagram-oauth-state',max_age=20*60)
    except (signing.BadSignature,signing.SignatureExpired):
        return False
    if not isinstance(payload,dict) or not payload.get('nonce'):
        return False
    expected_uid=payload.get('uid')
    if expected_uid is not None and getattr(request,'user',None) and request.user.is_authenticated:
        if str(request.user.pk) != str(expected_uid):
            return False
    return payload


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_json(url, *, form=None, timeout=12):
    # Refuse redirects so a token or app secret cannot leave the chosen host.
    data = urlencode(form).encode('utf-8') if form is not None else None
    request = Request(url, data=data, headers={'Accept': 'application/json'})
    with build_opener(_NoRedirects()).open(request, timeout=timeout) as response:
        return json.load(response)


def _meta_reachable(url, *, form=None):
    # Neither request contains credentials. Meta returns a structured error
    # for a token exchange with no fields and for a profile with no token.
    try:
        reply = _read_json(url, form=form, timeout=4)
    except HTTPError as exc:
        with exc:
            if exc.code not in (400, 401, 403, 405):
                return False
            try:
                reply = json.load(exc)
            except (OSError, ValueError, http.client.HTTPException):
                return False
    except (OSError, ValueError, http.client.HTTPException):
        return False
    if not isinstance(reply, dict):
        return False
    return isinstance(reply.get('error'), dict) or (
        'error_type' in reply and 'error_message' in reply
    )


def _available_oauth_route():
    if (_meta_reachable(INSTAGRAM_TOKEN_URL, form={})
            and _meta_reachable(INSTAGRAM_GRAPH_BASE + '/me')):
        return 'direct'
    if os.getenv('INSTAGRAM_ENABLE_BRIDGE') != '1':
        return None
    try:
        receipt = _read_json(INSTAGRAM_BRIDGE_BASE + '/health', timeout=4)
    except (OSError, ValueError, http.client.HTTPException):
        return None
    if isinstance(receipt, dict) and receipt.get('ok') is True and receipt.get('service') == 'greenlife-instagram-bridge':
        return 'bridge'
    return None


def _complete_instagram_oauth(data, route):
    if route == 'bridge' and os.getenv('INSTAGRAM_ENABLE_BRIDGE') == '1':
        request = Request(INSTAGRAM_BRIDGE_BASE + '/meta/oauth-complete',
                          data=json.dumps(data).encode('utf-8'),
                          headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
        with build_opener(_NoRedirects()).open(request, timeout=25) as response:
            return json.load(response)
    if route != 'direct':
        raise ValueError('Invalid Instagram OAuth route.')
    short = _read_json(INSTAGRAM_TOKEN_URL, form={
        'client_id': data['app_id'], 'client_secret': data['app_secret'],
        'grant_type': 'authorization_code', 'redirect_uri': data['redirect_uri'],
        'code': data['code'],
    })
    if isinstance(short, dict) and isinstance(short.get('data'), list) and len(short['data']) == 1:
        short = short['data'][0]
    if not isinstance(short, dict) or not short.get('access_token'):
        raise ValueError('Missing Instagram token.')
    # Save the actual lifetime even if Meta issues only a short-lived token.
    token = short['access_token']
    lifetime = int(short.get('expires_in') or 3600)
    try:
        extended = _read_json(INSTAGRAM_GRAPH_BASE + '/access_token?' + urlencode({
            'grant_type': 'ig_exchange_token', 'client_secret': data['app_secret'],
            'access_token': token,
        }))
        if isinstance(extended, dict) and extended.get('access_token') and extended.get('expires_in'):
            token = extended['access_token']
            lifetime = int(extended['expires_in'])
    except (OSError, ValueError, http.client.HTTPException):
        pass
    profile = _read_json(INSTAGRAM_GRAPH_BASE + '/me?' + urlencode({
        'fields': 'user_id,username', 'access_token': token,
    }))
    if not isinstance(profile, dict) or not profile.get('username'):
        raise ValueError('Instagram account identity unavailable.')
    return {'ok': True, 'access_token': token, 'expires_in': lifetime,
            'user_id': profile.get('user_id') or profile.get('id') or short.get('user_id'),
            'username': profile['username']}


@_executive_required
@require_http_methods(['GET','POST'])
def instagram_settings(request):
    config=InstagramIntegrationSettings.load()
    action = request.POST.get('action', '') if request.method == 'POST' else ''
    if action == 'bind_inbound':
        return bind_inbound(request, config)
    if action == 'show_verify_token' and not secure_token_request(request):
        messages.error(request, 'برای نمایش کد تأیید، تنظیمات استاف را از نشانی عمومی HTTPS باز کنید.')
        return redirect('instagram_settings')
    if request.method=='POST' and action != 'show_verify_token':
        app_id=(request.POST.get('app_id') or '').strip()
        app_secret=(request.POST.get('app_secret') or '').strip()
        if not app_id.isdigit():
            messages.error(request,'App ID باید فقط شناسه عددی Meta باشد؛ آدرس سایت یا URL وارد نکنید.')
            return redirect('instagram_settings')
        config.app_id=app_id
        if app_secret:
            config.app_secret_cipher=encrypt_secret(app_secret)
        if not config.verify_token_cipher:
            config.verify_token_cipher=encrypt_secret(secrets.token_urlsafe(32))
        config.is_enabled=request.POST.get('is_enabled')=='on'
        config.updated_by=request.user
        config.save(update_fields=['app_id', 'app_secret_cipher', 'verify_token_cipher', 'is_enabled', 'updated_by', 'updated_at'])
        messages.success(request,'تنظیمات Instagram با امنیت ذخیره شد.')
        return redirect('instagram_settings')

    response=render(request,'core/instagram_settings.html',{
        'config':config,
        'redirect_uri':_redirect_uri(request),
        'webhook_uri':_webhook_uri(request),
        'meta_app_url': f'https://developers.facebook.com/apps/{config.app_id}/' if config.app_id.isascii() and config.app_id.isdigit() else '',
        'page_choices': INSTAGRAM_PAGE_SOURCES.items(),
        'last_inbound': last_inbound_message(config.instagram_user_id),
        'verify_token': decrypt_secret(config.verify_token_cipher) if action == 'show_verify_token' else '',
        'has_app_secret':bool(config.app_secret_cipher),
        'has_verify_token':bool(config.verify_token_cipher),
    })
    response['Cache-Control']='no-store, private'
    response['Referrer-Policy']='no-referrer'
    return response


@_executive_required
@require_GET
def instagram_message_subscription(request):
    config = InstagramIntegrationSettings.load()
    account_id = config.instagram_user_id
    if not (request.is_secure() and config.is_enabled and config.is_configured and
            account_id.isascii() and account_id.isdigit() and len(account_id) <= 30):
        return redirect('instagram_settings')
    response = render(request, 'core/instagram_message_subscription.html', {
        'endpoint': f'https://graph.instagram.com/v27.0/{account_id}/subscribed_apps',
        'username': config.username,
    })
    response['Cache-Control'] = 'private, no-store'
    response['Referrer-Policy'] = 'no-referrer'
    response['Content-Security-Policy'] = (
        "default-src 'none'; style-src 'unsafe-inline'; form-action https://graph.instagram.com; "
        "frame-ancestors 'none'; base-uri 'none'"
    )
    return response


@_executive_required
@require_GET
def instagram_oauth_health(request):
    try:
        config=InstagramIntegrationSettings.load()
        state=_issue_oauth_state(request)
        auth_url=INSTAGRAM_OAUTH_URL+'?'+urlencode({
            'client_id':config.app_id,
            'redirect_uri':_redirect_uri(request),
            'response_type':'code',
            'scope':','.join(INSTAGRAM_SCOPES),
            'state':state,
        })
        parsed=urlsplit(auth_url)
        return JsonResponse({
            'ok':True,
            'configured':bool(config.is_configured),
            'authorize_host':parsed.hostname,
            'redirect_uri':_redirect_uri(request),
            'state_valid':bool(_consume_oauth_state(request,state)),
            'oauth_route':_available_oauth_route(),
        })
    except Exception as exc:
        return JsonResponse({
            'ok':False,
            'error_type':type(exc).__name__,
            'error':str(exc)[:300],
        },status=500)


@_executive_required
@require_GET
def instagram_oauth_start(request):
    config=InstagramIntegrationSettings.load()
    if not config.is_configured:
        messages.error(request,'ابتدا App ID و App Secret را در تنظیمات Instagram ذخیره کنید.')
        return redirect('instagram_settings')

    if config.is_enabled and config.is_connected and config.token_expires_at and config.token_expires_at > timezone.now():
        messages.info(request, 'پیج متصل است و توکن آن هنوز اعتبار دارد. برای بررسی دایرکت نیازی به ورود مجدد نیست.')
        return redirect('instagram_settings')

    route = _available_oauth_route()
    if not route:
        messages.error(request, 'مسیر اتصال استاف به اینستاگرام در دسترس نیست. فعلاً نیازی به ورود یا وارد کردن رمز نیست.')
        return redirect('instagram_settings')

    state=_issue_oauth_state(request, route)
    request.session['instagram_oauth_started_at']=timezone.now().isoformat()
    query={
        'client_id':config.app_id,
        'redirect_uri':_redirect_uri(request),
        'response_type':'code',
        'scope':','.join(INSTAGRAM_SCOPES),
        'state':state,
    }
    auth_url=INSTAGRAM_OAUTH_URL+'?'+urlencode(query)
    # Some reverse-proxy stacks rewrite external Location headers. Return a tiny
    # navigation document so the browser itself performs the absolute jump to Instagram.
    safe_url=escape(auth_url)
    script_url=json.dumps(auth_url)
    return HttpResponse(
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<noscript><meta http-equiv="refresh" content="0;url={safe_url}"></noscript>'
        '<title>Instagram Login</title></head><body>'
        f'<p><a href="{safe_url}" rel="noreferrer">Continue to Instagram</a></p>'
        f'<script>window.location.replace({script_url});</script>'
        '</body></html>'
    )


@require_GET
def instagram_oauth_callback(request):
    config=InstagramIntegrationSettings.load()
    state=request.GET.get('state')
    payload = _consume_oauth_state(request, state)
    if not payload:
        return HttpResponse('Instagram OAuth state validation failed.',status=400)

    if request.GET.get('error'):
        return HttpResponse('مجوز اتصال از اینستاگرام دریافت نشد.', status=400)

    code=(request.GET.get('code') or '').strip()
    if not code:
        return HttpResponse('Instagram authorization code is missing.',status=400)

    app_secret=decrypt_secret(config.app_secret_cipher)
    if not config.app_id or not app_secret:
        return HttpResponse('Instagram app credentials are not configured.',status=503)

    try:
        bridge=_complete_instagram_oauth({
            'app_id':config.app_id,
            'app_secret':app_secret,
            'redirect_uri':_redirect_uri(request),
            'code':code,
        }, payload.get('route', 'bridge'))
        if not bridge.get('ok'):
            raise ValueError('Instagram bridge did not complete OAuth.')

        token=str(bridge.get('access_token') or '')
        user_id=str(bridge.get('user_id') or '')
        username=str(bridge.get('username') or '')
        expires_in=int(bridge.get('expires_in') or 0)
        expected = config.username or os.environ.get('INSTAGRAM_EXPECTED_USERNAME', 'greenlifeclinics')
        if not token or not user_id.isascii() or not user_id.isdecimal() or username.casefold() != expected.lstrip('@').casefold():
            return HttpResponse('هویت پیج انتخاب‌شده با پیج مورد انتظار استاف مطابقت ندارد.',
                                status=400, content_type='text/plain; charset=utf-8')

        config.access_token_cipher=encrypt_secret(token)
        config.instagram_user_id=user_id
        config.username=username
        config.token_expires_at=timezone.now()+timedelta(seconds=expires_in) if expires_in else None
        config.connected_at=timezone.now()
        config.is_enabled=True
        config.save(update_fields=[
            'access_token_cipher','instagram_user_id','username','token_expires_at',
            'connected_at','is_enabled','updated_at',
        ])
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        # Provider errors may echo credentials or the callback URL.
        return HttpResponse(
            'استاف نتوانست اتصال اینستاگرام را تکمیل کند. رمز را دوباره وارد نکنید. مسیر سرور باید بررسی شود.',
            status=502, content_type='text/plain; charset=utf-8',
        )

    subscribed = False
    if payload.get('route') == 'direct':
        try:
            result = _read_json(INSTAGRAM_GRAPH_BASE + '/' + user_id + '/subscribed_apps', form={
                'access_token': token, 'subscribed_fields': 'messages',
            })
            subscribed = isinstance(result, dict) and result.get('success') is True
        except (OSError, ValueError, http.client.HTTPException):
            pass
    if request.user.is_authenticated:
        if not subscribed:
            messages.warning(request, 'دسترسی حساب ذخیره شد. فعال شدن دریافت دایرکت هنوز تأیید نشده است. ورود مجدد لازم نیست.')
        messages.success(request,f'Instagram @{config.username or "account"} با موفقیت متصل شد.')
        return redirect('instagram_settings')
    return HttpResponse(
        'حساب متصل شد. اشتراک دایرکت ثبت شد.' if subscribed else
        'حساب متصل شد. اشتراک دایرکت هنوز تأیید نشده است. ورود مجدد لازم نیست.',
        content_type='text/plain; charset=utf-8',
    )


@csrf_exempt
@require_http_methods(['GET','POST'])
def instagram_webhook(request):
    config=InstagramIntegrationSettings.load()

    if request.method=='GET':
        mode=request.GET.get('hub.mode')
        supplied=request.GET.get('hub.verify_token') or ''
        challenge=request.GET.get('hub.challenge') or ''
        expected=decrypt_secret(config.verify_token_cipher)
        if mode=='subscribe' and expected and hmac.compare_digest(supplied,expected):
            return HttpResponse(challenge,content_type='text/plain')
        return HttpResponse('Forbidden',status=403)

    raw=request.body or b''
    app_secret=decrypt_secret(config.app_secret_cipher)
    signature=request.headers.get('X-Hub-Signature-256','')
    if not app_secret:
        return JsonResponse({'ok':False,'error':'integration_unavailable'},status=503)
    expected_sig='sha256='+hmac.new(app_secret.encode('utf-8'),raw,hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(signature,expected_sig):
        return JsonResponse({'ok':False,'error':'invalid_signature'},status=403)

    try:
        payload=json.loads(raw.decode('utf-8') or '{}')
    except (UnicodeDecodeError,json.JSONDecodeError):
        return JsonResponse({'ok':False,'error':'invalid_json'},status=400)

    if not isinstance(payload, dict):
        return JsonResponse({'ok':False,'error':'invalid_json'},status=400)
    digest=hashlib.sha256(raw).hexdigest()
    event,created=InstagramWebhookEvent.objects.get_or_create(
        event_hash=digest,
        defaults={'payload':payload,'status':'received'},
    )
    process_dm_delivery(event, config)
    return JsonResponse({'ok':True,'event_id':event.id,'duplicate':not created},status=200)
