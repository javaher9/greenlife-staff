"""Owner-authorized, re-uploaded exact batch; no private source data in review token."""
from django.contrib import admin
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, OperationalError
from django.template.response import TemplateResponse
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods
from .crm_batch_preview import MAX_FILE
from .farsicom_approved_batch import allowed_actor,apply_enabled,preview_batch,apply_batch,MANIFEST_LIMIT

SALT='core.farsicom.approved_batch.v1'

def _files(request):
    if set(request.FILES)!={'profiles','finance','manifest'} or any(len(request.FILES.getlist(k))!=1 for k in request.FILES):
        raise ValueError('دو فایل اصلی و مانیفست تأییدشده لازم است.')
    return (request.FILES['profiles'].read(MAX_FILE+1),request.FILES['finance'].read(MAX_FILE+1),
            request.FILES['manifest'].read(MANIFEST_LIMIT+1))

@sensitive_post_parameters('review_token','confirm')
@require_http_methods(['GET','POST'])
def approved_batch_view(request):
    if not allowed_actor(request.user) or request.session.get('impersonator_user_id'):
        raise PermissionDenied
    ctx={**admin.site.each_context(request),'title':'انتقال کنترل‌شده مشتری و فیش فارسیکام','apply_enabled':apply_enabled()}
    if request.method=='POST':
        try:
            files=_files(request)
            action=request.POST.get('action')
            if action=='preview':
                plan=preview_batch(*files)
                ctx.update(summary=plan['summary'],issues=plan['issues'],digest=plan['digest'])
                if not plan['issues'] and apply_enabled():
                    ctx['review_token']=signing.dumps({'actor':request.user.pk,'digest':plan['digest']},salt=SALT)
            elif action=='apply':
                if request.POST.get('confirm')!='approve-exact-batch':raise PermissionDenied
                token=signing.loads(request.POST.get('review_token',''),salt=SALT,max_age=1800)
                if token.get('actor')!=request.user.pk:raise PermissionDenied
                ctx['applied']=apply_batch(*files,actor=request.user,approved=True,expected_digest=token['digest'])
            else:raise ValueError('فقط پیش‌نمایش یا تأیید صریح همان بسته مجاز است.')
        except signing.BadSignature:ctx['error']='پیش‌نمایش منقضی یا نامعتبر است؛ دوباره بررسی کنید.'
        except ValueError as e:ctx['error']=str(e)[:250]
        except IntegrityError:ctx['error']='تعارض یکتایی؛ هیچ ثبت ناقصی انجام نشد.'
        except OperationalError as e:
            if getattr(e.__cause__,'sqlstate',None) not in ('40001','40P01','55P03'):raise
            ctx['error']='داده هم‌زمان تغییر کرد؛ پیش‌نمایش تازه بگیرید.'
    return TemplateResponse(request,'admin/core/patientprofile/approved_batch.html',ctx,status=400 if 'error' in ctx else 200)
