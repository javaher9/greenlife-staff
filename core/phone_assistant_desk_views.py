"""Private management desk. No automatic transport, recording ingestion or external messaging."""
import hashlib
import hmac
import os
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, When, Value, BooleanField, Count
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods
from .lead_ingest_views import _normalize_valid_lead_phone
from .models import AuditLog, PhoneAssistantKnowledge, PhoneAssistantProspect, PhoneVoiceSample
from .phone_center_views import can_access_phone_center, PHONE_ASSISTANTS
from .views import _is_executive_user


def _owner(user):
    return can_access_phone_center(user) and (user.is_superuser or _is_executive_user(user))


def _audit(request,action,obj):
    AuditLog.objects.create(actor=request.user,action='voice_desk_'+action,path=request.path,method='POST',object_type=type(obj).__name__,object_id=str(obj.pk))


@login_required
@never_cache
@require_http_methods(['GET','POST'])
def assistant_desk(request):
    if not can_access_phone_center(request.user): raise PermissionDenied
    manager=_owner(request.user)
    error=''
    if request.method=='POST':
        if not manager: raise PermissionDenied
        action=request.POST.get('action')
        if action=='knowledge_save':
            scope=request.POST.get('assistant','all'); question=request.POST.get('question','').strip(); answer=request.POST.get('answer','').strip(); status=request.POST.get('status','draft'); pk=request.POST.get('id','')
            if scope not in dict(PhoneAssistantKnowledge.SCOPES) or status not in dict(PhoneAssistantKnowledge.STATE) or not 1<=len(question)<=220 or not 1<=len(answer)<=2400 or (pk and not pk.isdecimal()):
                error='پرسش، پاسخ یا وضعیت معتبر نیست.'
            else:
                with transaction.atomic():
                    obj=get_object_or_404(PhoneAssistantKnowledge.objects.select_for_update(),pk=int(pk)) if pk else PhoneAssistantKnowledge()
                    obj.assistant=scope;obj.question=question;obj.answer=answer;obj.status=status;obj.updated_by=request.user;obj.full_clean();obj.save();_audit(request,'knowledge',obj)
                return redirect('phone_assistant_desk')
        elif action=='prospect_import':
            raw=request.POST.get('numbers',''); evidence=request.POST.get('consent_source','').strip(); consent=request.POST.get('contact_permission')=='yes'
            lines=[line.strip() for line in raw.splitlines() if line.strip()]
            nums=[_normalize_valid_lead_phone(line) for line in lines]
            if not 1<=len(lines)<=100 or any(not num for num in nums) or len(evidence)>220 or (consent and not evidence):
                error='حداکثر 100 شماره معتبر، هر خط یک شماره؛ برای اجازه تماس، منبع رضایت را بنویسید.'
            else:
                with transaction.atomic():
                    for phone in dict.fromkeys(nums):
                        obj,created=PhoneAssistantProspect.objects.get_or_create(phone=phone,defaults={'consent_source':evidence,'contact_permission':consent,'status':'ready' if consent else 'review','created_by':request.user})
                        # Never revive a duplicate opt-out or retry a prior job on import.
                        if created:_audit(request,'prospect',obj)
                return redirect('phone_assistant_desk')
        elif action=='prospect_stop':
            pk=request.POST.get('id','')
            if not pk.isdecimal(): error='شناسه معتبر نیست.'
            else:
                with transaction.atomic():
                    obj=get_object_or_404(PhoneAssistantProspect.objects.select_for_update(),pk=int(pk))
                    obj.do_not_contact=True;obj.status='cancelled';obj.save(update_fields=['do_not_contact','status','updated_at']);_audit(request,'stop',obj)
                return redirect('phone_assistant_desk')
        else:error='درخواست معتبر نیست.'
    knowledge=PhoneAssistantKnowledge.objects.all()
    # Do not load recording bytes in the table or expose them to non-owners.
    prospects=PhoneAssistantProspect.objects.defer('recording_data').annotate(has_recording=Case(When(recording_consent=True,recording_data__isnull=False,then=Value(True)),default=Value(False),output_field=BooleanField()))
    counts={row['status']:row['total'] for row in PhoneAssistantProspect.objects.values('status').annotate(total=Count('pk'))}
    stats={'total':sum(counts.values()),'ready':counts.get('ready',0),'needs_review':counts.get('review',0),'interested':counts.get('interested',0)+counts.get('transferred',0)+counts.get('booked',0),'booked':counts.get('booked',0),'finished':sum(counts.get(k,0) for k in ('unanswered','declined','interested','transferred','booked','failed','cancelled')),'recorded':PhoneAssistantProspect.objects.filter(recording_consent=True,recording_data__isnull=False).count()}
    installed=set(PhoneVoiceSample.objects.values_list('assistant',flat=True))
    assistants=[{**a,'sample_available':a['id'] in installed} for a in PHONE_ASSISTANTS]
    return render(request,'core/phone_assistant_desk.html',{'knowledge':Paginator(knowledge,25).get_page(request.GET.get('kpage')),'prospects':Paginator(prospects,50).get_page(request.GET.get('page')),'manager':manager,'error':error,'scopes':PhoneAssistantKnowledge.SCOPES,'states':PhoneAssistantKnowledge.STATE,'auto_dispatch':False,'stats':stats,'assistants':assistants,'approved_count':PhoneAssistantKnowledge.objects.filter(status='approved').count()})


@login_required
@never_cache
@require_GET
def assistant_recording(request,pk):
    if not _owner(request.user):raise PermissionDenied
    obj=get_object_or_404(PhoneAssistantProspect,pk=pk,recording_consent=True)
    if not obj.recording_data:raise Http404
    data=bytes(obj.recording_data)
    if len(data)>2*1024*1024 or not data.startswith(b'OggS'):raise Http404
    return HttpResponse(data,content_type='audio/ogg',headers={'Content-Disposition':'inline','X-Content-Type-Options':'nosniff'})


@never_cache
@require_GET
def assistant_knowledge_read(request):
    # Separate token; feature disabled until explicitly provisioned. No query-string tokens.
    auth=request.headers.get('Authorization',''); digest=os.environ.get('VOICE_KNOWLEDGE_TOKEN_SHA256','')
    if os.environ.get('VOICE_KNOWLEDGE_ENABLED')!='1' or not digest or not auth.startswith('Bearer ') or not hmac.compare_digest(hashlib.sha256(auth[7:].encode()).hexdigest(),digest):return JsonResponse({'ok':False},status=403)
    scope=request.GET.get('assistant','')
    if scope not in {'rose','yasaman','camellia'}:return JsonResponse({'ok':False},status=400)
    return JsonResponse({'ok':True,'items':list(PhoneAssistantKnowledge.objects.filter(status='approved',assistant__in=['all',scope]).values('question','answer','assistant','updated_at')[:300])},json_dumps_params={'ensure_ascii':False})
