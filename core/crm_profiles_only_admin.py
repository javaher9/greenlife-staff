"""Separate authorized profile-only preview/apply UI, bound to exact manifest."""
from django.contrib import admin
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError,OperationalError
from django.template.response import TemplateResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods
from .crm_batch_preview import MAX_FILE
from .farsicom_approved_batch import MANIFEST_LIMIT
from .crm_profiles_only import allowed_actor,apply_enabled,preview_profiles,apply_profiles
from .crm_profiles_permits import permit_actor,decode_permit,verify_permit_files,permit_consumed
SALT='core.farsicom.profiles_only.v1'


def _files(request):
    if set(request.FILES)!={'profiles','finance','manifest'} or any(len(request.FILES.getlist(k))!=1 for k in request.FILES):
        raise ValueError('دو فایل اصلی و مانیفست پرونده لازم است.')
    return (request.FILES['profiles'].read(MAX_FILE+1),request.FILES['finance'].read(MAX_FILE+1),request.FILES['manifest'].read(MANIFEST_LIMIT+1))

@never_cache
@sensitive_post_parameters('review_token','confirm','owner_permit')
@require_http_methods(['GET','POST'])
def profiles_only_view(request):
    if request.session.get('impersonator_user_id'):raise PermissionDenied
    # GET ?permit=1 exposes only an empty form to otherwise eligible Staff.
    # No patient preview is accessible without the signed permit or the
    # existing explicitly configured legacy gate. Never put a token in a URL.
    permit_mode=request.GET.get('permit')=='1' or (request.method=='POST' and 'owner_permit' in request.POST)
    if permit_mode:
        if not permit_actor(request.user):raise PermissionDenied
    elif not allowed_actor(request.user):raise PermissionDenied
    ctx={**admin.site.each_context(request),'title':'انتقال کنترل‌شده فقط پرونده مشتری','apply_enabled':False,'permit_mode':permit_mode}
    if request.method=='POST':
        try:
            permit=None;raw_permit=None
            if permit_mode:
                if len(request.POST.getlist('owner_permit'))!=1:raise PermissionDenied
                raw_permit=request.POST['owner_permit'];permit=decode_permit(raw_permit,request.user)
                if permit_consumed(permit):raise PermissionDenied
            files=_files(request)
            if permit is not None:verify_permit_files(permit,files)
            ctx['apply_enabled']=permit is not None or apply_enabled(files[2]);action=request.POST.get('action')
            if action=='preview':
                plan=preview_profiles(*files);ctx.update(summary=plan['summary'],issues=plan['issues'],rows=plan['rows'],digest=plan['digest'])
                if not plan['issues'] and ctx['apply_enabled']:
                    binding={'actor':request.user.pk,'digest':plan['digest']}
                    if permit is not None:
                        binding['permit_nonce']=permit['nonce'];ctx['owner_permit']=raw_permit
                    ctx['review_token']=signing.dumps(binding,salt=SALT)
            elif action=='apply':
                if not ctx['apply_enabled'] or request.POST.get('confirm')!='approve-profile-only':raise PermissionDenied
                token=signing.loads(request.POST.get('review_token',''),salt=SALT,max_age=900)
                keys={'actor','digest'}|({'permit_nonce'} if permit is not None else set())
                if not isinstance(token,dict) or set(token)!=keys or token.get('actor')!=request.user.pk or (permit is not None and token.get('permit_nonce')!=permit['nonce']):raise PermissionDenied
                ctx['applied']=apply_profiles(*files,actor=request.user,approved=True,expected_digest=token['digest'],owner_permit=raw_permit)
            else:raise ValueError('فقط پیش‌نمایش یا تأیید صریح همان پرونده‌ها مجاز است.')
        except signing.BadSignature:ctx['error']='پیش‌نمایش منقضی یا نامعتبر است؛ دوباره بررسی کنید.'
        except ValueError as e:ctx['error']=str(e)[:250]
        except IntegrityError:ctx['error']='تعارض یکتایی؛ هیچ پرونده ناقصی ثبت نشد.'
        except OperationalError as e:
            if getattr(e.__cause__, 'sqlstate',None) not in ('40001','40P01','55P03'):raise
            ctx['error']='داده هم‌زمان تغییر کرد؛ پیش‌نمایش تازه بگیرید.'
    return TemplateResponse(request,'admin/core/patientprofile/profiles_only.html',ctx,status=400 if 'error' in ctx else 200)
