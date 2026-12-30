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
SALT='core.farsicom.profiles_only.v1'


def _files(request):
    if set(request.FILES)!={'profiles','finance','manifest'} or any(len(request.FILES.getlist(k))!=1 for k in request.FILES):
        raise ValueError('دو فایل اصلی و مانیفست پرونده لازم است.')
    return (request.FILES['profiles'].read(MAX_FILE+1),request.FILES['finance'].read(MAX_FILE+1),request.FILES['manifest'].read(MANIFEST_LIMIT+1))

@never_cache
@sensitive_post_parameters('review_token','confirm')
@require_http_methods(['GET','POST'])
def profiles_only_view(request):
    if not allowed_actor(request.user) or request.session.get('impersonator_user_id'):raise PermissionDenied
    ctx={**admin.site.each_context(request),'title':'انتقال کنترل‌شده فقط پرونده مشتری','apply_enabled':False}
    if request.method=='POST':
        try:
            files=_files(request);ctx['apply_enabled']=apply_enabled(files[2]);action=request.POST.get('action')
            if action=='preview':
                plan=preview_profiles(*files);ctx.update(summary=plan['summary'],issues=plan['issues'],rows=plan['rows'],digest=plan['digest'])
                if not plan['issues'] and ctx['apply_enabled']:
                    ctx['review_token']=signing.dumps({'actor':request.user.pk,'digest':plan['digest']},salt=SALT)
            elif action=='apply':
                if not ctx['apply_enabled'] or request.POST.get('confirm')!='approve-profile-only':raise PermissionDenied
                token=signing.loads(request.POST.get('review_token',''),salt=SALT,max_age=900)
                if token.get('actor')!=request.user.pk:raise PermissionDenied
                ctx['applied']=apply_profiles(*files,actor=request.user,approved=True,expected_digest=token['digest'])
            else:raise ValueError('فقط پیش‌نمایش یا تأیید صریح همان پرونده‌ها مجاز است.')
        except signing.BadSignature:ctx['error']='پیش‌نمایش منقضی یا نامعتبر است؛ دوباره بررسی کنید.'
        except ValueError as e:ctx['error']=str(e)[:250]
        except IntegrityError:ctx['error']='تعارض یکتایی؛ هیچ پرونده ناقصی ثبت نشد.'
        except OperationalError as e:
            if getattr(e.__cause__, 'sqlstate',None) not in ('40001','40P01','55P03'):raise
            ctx['error']='داده هم‌زمان تغییر کرد؛ پیش‌نمایش تازه بگیرید.'
    return TemplateResponse(request,'admin/core/patientprofile/profiles_only.html',ctx,status=400 if 'error' in ctx else 200)
