"""Private management desk. No automatic transport, recording ingestion or external messaging."""
import hashlib
import json
import hmac
import os
import re
from datetime import timedelta
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError, RequestDataTooBig
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, When, Value, BooleanField, Count, Q, F
from django.db.models.functions import TruncDate
from django.utils import timezone
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from django.views.decorators.csrf import csrf_exempt
from .lead_ingest_views import _normalize_valid_lead_phone
from .models import AuditLog, PhoneAssistantKnowledge, PhoneAssistantProspect, PhoneVoiceSample, PhoneAssistantCallEvent, PhoneAssistantProfile, PhoneAssistantOutboundContent, PhoneAssistantContentDelivery
from .phone_center_views import can_access_phone_center, PHONE_ASSISTANTS
from .jalali import format_jalali
from .phone_assistant_analysis import analyze_call
from .phone_unanswered_questions import normalize, safe_question, capture_key
from .phone_assistant_desk_models import ROSE_DAVOODI_KNOWLEDGE, ROSE_DAVOODI_MEMBERS, knowledge_scope, applicable_knowledge_scopes
from .views import _is_executive_user


def _owner(user):
    return can_access_phone_center(user) and (user.is_superuser or _is_executive_user(user))


def _audit(request,action,obj):
    AuditLog.objects.create(actor=request.user,action='voice_desk_'+action,path=request.path,method='POST',object_type=type(obj).__name__,object_id=str(obj.pk))



def _roster():
    ordered={a['id']:{**a,'state':'unverified','state_label':'اتصال تأیید نشده','daily_call_target':0,'daily_appointment_target':0} for a in PHONE_ASSISTANTS}
    for profile in PhoneAssistantProfile.objects.all():
        item=ordered.get(profile.slug,{'id':profile.slug,'name':profile.name,'role':profile.role})
        if profile.heartbeat_at and timezone.now()-timedelta(seconds=45)<=profile.heartbeat_at<=timezone.now()+timedelta(seconds=5):
            item.update(state=profile.runtime_state,state_label=profile.get_runtime_state_display(),elapsed_seconds=max(0,int((timezone.now()-profile.state_since).total_seconds())) if profile.state_since else 0)
        else:item.update(state='unverified',state_label='اتصال تأیید نشده')
        item.update(daily_call_target=profile.daily_call_target,daily_appointment_target=profile.daily_appointment_target)
        ordered[profile.slug]=item
    return list(ordered.values())


def _daily_performance(raw_days,roster):
    try:
        days=max(1,min(31,int(raw_days or 7)))
    except (ValueError,TypeError):
        days=7
    today=timezone.localdate()
    first=today-timedelta(days=days-1)
    tz=timezone.get_current_timezone()
    prospects=PhoneAssistantProspect.objects.annotate(day=TruncDate('created_at',tzinfo=tz)).filter(day__range=(first,today))
    events=PhoneAssistantCallEvent.objects.annotate(day=TruncDate('occurred_at',tzinfo=tz)).filter(day__range=(first,today))
    new={(r['day'],r['assistant']):r['n'] for r in prospects.values('day','assistant').annotate(n=Count('pk'))}
    agg=dict(called=Count('prospect_id',distinct=True),attempts=Count('pk'),answered=Count('prospect_id',filter=Q(answered=True),distinct=True),interested=Count('prospect_id',filter=Q(interested=True),distinct=True),appointments=Count('appointment_id',distinct=True),sms=Count('pk',filter=Q(sms_sent=True)))
    by={(r['day'],r['assistant']):r for r in events.values('day','assistant').annotate(**agg)}
    rows=[]
    for i in range(days):
        day=today-timedelta(days=i)
        for a in roster:
            values=by.get((day,a['id']),{})
            rows.append({'day':format_jalali(day,persian_digits=False),'assistant':a['id'],'name':a['name'],'assigned':new.get((day,a['id']),0),**{k:values.get(k,0) for k in agg}})
    today_events=events.filter(day=today)
    top=today_events.aggregate(**agg)
    top['assigned']=prospects.filter(day=today).count()
    return rows,top,days

@login_required
@never_cache
@require_http_methods(['GET','POST'])
def assistant_desk(request):
    if not can_access_phone_center(request.user): raise PermissionDenied
    manager=_owner(request.user)
    recordings_only=request.GET.get('recordings')=='1'
    if recordings_only and not manager:raise PermissionDenied
    roster=_roster(); ids={a['id'] for a in roster}
    # Only the knowledge dropdown groups Rose and Davoodi; telephony keeps individual IDs.
    scopes=[('all','مشترک'),(ROSE_DAVOODI_KNOWLEDGE,'رز و داوودی')]+[(a['id'],a['name']) for a in roster if a['id'] not in ROSE_DAVOODI_MEMBERS]
    valid_knowledge_scopes=set(dict(scopes)) | set(ROSE_DAVOODI_MEMBERS)
    error=''
    if request.method=='POST':
        if not manager: raise PermissionDenied
        action=request.POST.get('action')
        if action=='profile_add':
            slug=request.POST.get('slug','').strip().lower(); name=request.POST.get('name','').strip(); role=request.POST.get('role','').strip()
            if not re.fullmatch(r'[a-z][a-z0-9-]{1,11}',slug) or slug in {'all',ROSE_DAVOODI_KNOWLEDGE} or slug in ids or not 1<=len(name)<=40 or not 1<=len(role)<=120 or len(roster)>=30:
                error='شناسه یا مشخصات دستیار معتبر نیست.'
            else:
                with transaction.atomic():
                    obj=PhoneAssistantProfile.objects.create(slug=slug,name=name,role=role);_audit(request,'profile',obj)
                return redirect('phone_assistant_desk')
        elif action=='prepare_content':
            try:
                pk=int(request.POST.get('id','')); channel=request.POST.get('channel',''); ids=request.POST.getlist('content_ids')
                if channel not in {'sms','whatsapp'} or not 1<=len(ids)<=5 or any(not i.isdecimal() for i in ids):raise ValueError()
                with transaction.atomic():
                    event=get_object_or_404(PhoneAssistantCallEvent.objects.select_for_update().select_related('prospect'),pk=pk)
                    consent_at=event.sms_consent_at if channel=='sms' and event.sms_consent else event.whatsapp_consent_at if channel=='whatsapp' and event.whatsapp_consent else None
                    if not event.answered or event.prospect.do_not_contact or not consent_at or consent_at>timezone.now() or consent_at<event.occurred_at:raise ValidationError('رضایت زمان‌دار همان کانال لازم است.')
                    content=list(PhoneAssistantOutboundContent.objects.filter(pk__in=ids,approved=True))
                    if len(content)!=len(set(ids)) or any(not (c.sms_allowed if channel=='sms' else c.whatsapp_allowed) for c in content):raise ValidationError('فقط محتوای تأییدشدهٔ همان کانال قابل انتخاب است.')
                    for c in content:
                        # Snapshot the exact selected material, but never send here.
                        obj,created=PhoneAssistantContentDelivery.objects.get_or_create(call=event,content=c,channel=channel,defaults={'consent_at':consent_at,'payload':{'title':c.title,'url':c.url,'body':c.body,'template':c.whatsapp_template},'created_by':request.user})
                        if created:_audit(request,'prepare_content',obj)
                return redirect('phone_assistant_call_detail',pk=pk)
            except (ValueError,TypeError,ValidationError) as exc:
                error='آماده‌سازی انجام نشد؛ رضایت کانال، محتوای مجاز و وضعیت مخاطب را بررسی کنید.'
        elif action=='call_analyze':
            pk=request.POST.get('id','')
            if not pk.isdecimal():error='شناسه تماس معتبر نیست.'
            else:
                with transaction.atomic():
                    event=get_object_or_404(PhoneAssistantCallEvent.objects.select_for_update().defer('recording_data'),pk=int(pk))
                    for key,value in analyze_call(event).items():setattr(event,key,value)
                    event.save(update_fields=['summary','next_action','decline_reason','analysis_state']);_audit(request,'analysis',event)
                return redirect('phone_assistant_call_detail',pk=event.pk)
        elif action=='profile_target':
            slug=request.POST.get('assistant',''); a=next((a for a in roster if a['id']==slug),None)
            try:
                calls=int(request.POST.get('call_target',''));appointments=int(request.POST.get('appointment_target',''))
                if not a or not 0<=calls<=10000 or not 0<=appointments<=1000:raise ValueError()
            except (TypeError,ValueError):error='هدف روزانه معتبر نیست.'
            else:
                with transaction.atomic():
                    obj,_=PhoneAssistantProfile.objects.select_for_update().get_or_create(slug=slug,defaults={'name':a['name'],'role':a['role']})
                    obj.daily_call_target=calls;obj.daily_appointment_target=appointments;obj.save(update_fields=['daily_call_target','daily_appointment_target']);_audit(request,'target',obj)
                return redirect('phone_assistant_desk')
        elif action=='knowledge_save':
            scope=request.POST.get('assistant','all'); question=request.POST.get('question','').strip(); answer=request.POST.get('answer','').strip(); status=request.POST.get('status','draft'); pk=request.POST.get('id','')
            if scope not in valid_knowledge_scopes or status not in dict(PhoneAssistantKnowledge.STATE) or not 1<=len(question)<=220 or len(answer)>2400 or (pk and not pk.isdecimal()) or (not answer and status=='approved'):
                error='پرسش، پاسخ یا وضعیت معتبر نیست؛ برای تأیید پاسخ لازم است.'
            else:
                with transaction.atomic():
                    obj=get_object_or_404(PhoneAssistantKnowledge.objects.select_for_update(),pk=int(pk)) if pk else PhoneAssistantKnowledge()
                    # Captured wording/scope are fixed so its dedupe key remains valid.
                    if obj.captured_key and (obj.assistant!=scope or obj.question!=question):
                        error='سؤال جمع‌آوری‌شده و دستیار آن قابل تغییر نیست؛ فقط پاسخ و وضعیت را ویرایش کنید.'
                    elif not answer and not obj.captured_key:
                        error='پاسخ لازم است.'
                    else:
                        obj.assistant=scope;obj.question=question;obj.answer=answer;obj.status=status;obj.updated_by=request.user
                        obj.full_clean();obj.save();_audit(request,'knowledge',obj)
                if not error:return redirect(reverse('phone_assistant_desk')+'#knowledge')
        elif action=='prospect_import':
            raw=request.POST.get('numbers',''); evidence=request.POST.get('consent_source','').strip(); consent=request.POST.get('contact_permission')=='yes'; assistant=request.POST.get('assistant','rose')
            lines=[line.strip() for line in raw.splitlines() if line.strip()]
            nums=[_normalize_valid_lead_phone(line) for line in lines]
            if not 1<=len(lines)<=100 or any(not num for num in nums) or len(evidence)>220 or (consent and not evidence) or assistant not in ids:
                error='حداکثر 100 شماره معتبر، هر خط یک شماره؛ برای اجازه تماس، منبع رضایت را بنویسید.'
            else:
                with transaction.atomic():
                    for phone in dict.fromkeys(nums):
                        obj,created=PhoneAssistantProspect.objects.get_or_create(phone=phone,defaults={'assistant':assistant,'consent_source':evidence,'contact_permission':consent,'status':'ready' if consent else 'review','created_by':request.user})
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
    unanswered=PhoneAssistantKnowledge.objects.filter(status='draft',answer='',captured_key__isnull=False).order_by('-received_count','-updated_at','-pk')
    knowledge=PhoneAssistantKnowledge.objects.exclude(status='draft',answer='',captured_key__isnull=False)
    # Do not load recording bytes in the table or expose them to non-owners.
    prospects=PhoneAssistantProspect.objects.defer('recording_data').annotate(has_recording=Case(When(recording_consent=True,recording_data__isnull=False,then=Value(True)),default=Value(False),output_field=BooleanField()))
    counts={row['status']:row['total'] for row in PhoneAssistantProspect.objects.values('status').annotate(total=Count('pk'))}
    stats={'total':sum(counts.values()),'calling':counts.get('calling',0),'ready':counts.get('ready',0),'needs_review':counts.get('review',0),'interested':counts.get('interested',0)+counts.get('transferred',0)+counts.get('booked',0),'booked':counts.get('booked',0),'finished':sum(counts.get(k,0) for k in ('unanswered','declined','interested','transferred','booked','failed','cancelled')),'recorded':PhoneAssistantProspect.objects.filter(recording_consent=True,recording_data__isnull=False).count()}
    recent_calls=PhoneAssistantCallEvent.objects.select_related('prospect').defer('recording_data','prospect__recording_data','transcript').annotate(has_recording=Case(When(recording_consent=True,recording_data__isnull=False,then=Value(True)),default=Value(False),output_field=BooleanField())).order_by('-occurred_at','-pk')
    recording_page=None
    if recordings_only:
        recording_page=Paginator(recent_calls.filter(recording_consent=True,recording_data__isnull=False).exclude(recording_data=b''),30).get_page(request.GET.get('rpage'))
        recent_calls=recording_page
    else:
        recent_calls=recent_calls[:30]
    daily_rows,today_stats,days=_daily_performance(request.GET.get('days'),roster)
    installed=set(PhoneVoiceSample.objects.values_list('assistant',flat=True))
    today_by={r['assistant']:r for r in daily_rows[:len(roster)]}
    assistants=[]
    for a in roster:
        t=today_by[a['id']];call_target=a.get('daily_call_target',0);appointment_target=a.get('daily_appointment_target',0)
        assistants.append({**a,'sample_available':a['id'] in installed,'today':t,'answer_rate':round(t['answered']/t['called']*100) if t['called'] else None,'booking_rate':round(t['appointments']/t['answered']*100) if t['answered'] else None,'call_progress':min(100,round(t['called']/call_target*100)) if call_target else None,'appointment_progress':min(100,round(t['appointments']/appointment_target*100)) if appointment_target else None})
    return render(request,'core/phone_assistant_desk.html',{'knowledge':Paginator(knowledge,25).get_page(request.GET.get('kpage')),'unanswered':Paginator(unanswered,25).get_page(request.GET.get('upage')) if manager else None,'unanswered_count':unanswered.count() if manager else 0,'capture_enabled':os.environ.get('VOICE_UNANSWERED_ENABLED')=='1' and bool(re.fullmatch(r'[a-f0-9]{64}',os.environ.get('VOICE_UNANSWERED_TOKEN_SHA256',''))),'prospects':Paginator(prospects,50).get_page(request.GET.get('page')),'manager':manager,'error':error,'scopes':scopes,'roster':roster,'states':PhoneAssistantKnowledge.STATE,'auto_dispatch':False,'stats':stats,'daily_rows':daily_rows,'recent_calls':recent_calls,'recording_page':recording_page,'recordings_only':recordings_only,'today_stats':today_stats,'days':days,'assistants':assistants,'approved_count':PhoneAssistantKnowledge.objects.filter(status='approved').exclude(answer='').count()})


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
    if scope not in {a['id'] for a in _roster()}:return JsonResponse({'ok':False},status=400)
    return JsonResponse({'ok':True,'items':list(PhoneAssistantKnowledge.objects.filter(status='approved',assistant__in=applicable_knowledge_scopes(scope)).exclude(answer='').values('question','answer','assistant','updated_at')[:300])},json_dumps_params={'ensure_ascii':False})


@csrf_exempt
@never_cache
@require_POST
def assistant_unanswered_capture(request):
    """Capture only a consented, generalized business question (never raw speech)."""
    auth=request.headers.get('Authorization','')
    digest=os.environ.get('VOICE_UNANSWERED_TOKEN_SHA256','')
    if (os.environ.get('VOICE_UNANSWERED_ENABLED')!='1' or
        not request.is_secure() or not re.fullmatch(r'[a-f0-9]{64}',digest) or
        not auth.startswith('Bearer ') or len(auth)>300 or
        not hmac.compare_digest(hashlib.sha256(auth[7:].encode()).hexdigest(),digest)):
        return JsonResponse({'ok':False},status=403)
    try:
        if request.content_type!='application/json' or len(request.body)>4096:raise ValueError()
        body=json.loads(request.body)
        if (not isinstance(body,dict) or set(body)!={'assistant','question','generalized','consent'} or
            body['generalized'] is not True or body['consent'] is not True):raise ValueError()
        scope=body['assistant']
        if not isinstance(scope,str) or scope not in {a['id'] for a in _roster()}:raise ValueError()
        canonical=safe_question(body['question'])
    except (ValueError,TypeError,UnicodeError,RequestDataTooBig):
        return JsonResponse({'ok':False,'error':'invalid_generalized_question'},status=400)
    shared_scope=knowledge_scope(scope)
    key=capture_key(shared_scope,canonical)
    with transaction.atomic():
        # Do not create an unseen-question draft if the same normalized question
        # is already in the applicable reviewed/draft bank.
        known=PhoneAssistantKnowledge.objects.filter(assistant__in=applicable_knowledge_scopes(scope),captured_key__isnull=True).exclude(status='archived').values_list('question',flat=True)
        if any(normalize(q)==normalize(canonical) for q in known.iterator(chunk_size=200)):
            return JsonResponse({'ok':True,'known':True,'created':False})
        # Preserve any legacy captured row and its original digest/answer. For new
        # Rose/Davoodi questions, one group digest deduplicates both assistants.
        legacy_keys=[capture_key(member,canonical) for member in ROSE_DAVOODI_MEMBERS] if shared_scope==ROSE_DAVOODI_KNOWLEDGE else []
        obj=PhoneAssistantKnowledge.objects.filter(captured_key__in=legacy_keys).order_by('pk').first()
        if obj is None:
            obj,created=PhoneAssistantKnowledge.objects.get_or_create(captured_key=key,defaults={
                'assistant':shared_scope,'question':canonical,'answer':'','status':'draft','received_count':1,
            })
        else:
            created=False
        if not created:
            # Only count; never reset a human-written answer or approval/archive.
            PhoneAssistantKnowledge.objects.filter(pk=obj.pk,received_count__lt=2147483647).update(received_count=F('received_count')+1)
        return JsonResponse({'ok':True,'created':created},status=201 if created else 200)


@login_required
@never_cache
@require_GET
def assistant_event_recording(request,pk):
    if not _owner(request.user):raise PermissionDenied
    obj=get_object_or_404(PhoneAssistantCallEvent,pk=pk,recording_consent=True)
    if not obj.recording_data:raise Http404
    data=bytes(obj.recording_data)
    if len(data)>2*1024*1024 or not data.startswith(b'OggS'):raise Http404
    return HttpResponse(data,content_type='audio/ogg',headers={'Content-Disposition':'inline','X-Content-Type-Options':'nosniff'})

@login_required
@never_cache
@require_GET
def assistant_call_detail(request,pk):
    if not _owner(request.user):raise PermissionDenied
    event=get_object_or_404(PhoneAssistantCallEvent.objects.select_related('prospect').defer('recording_data','prospect__recording_data'),pk=pk)
    return render(request,'core/phone_assistant_call_detail.html',{'event':event,'show_transcript':event.transcription_consent,'contents':PhoneAssistantOutboundContent.objects.filter(approved=True),'deliveries':event.content_deliveries.all()})

@csrf_exempt
@never_cache
@require_POST
def assistant_heartbeat(request):
    """Status-only telemetry, disabled by default. Does not start or join a call."""
    auth=request.headers.get('Authorization','');digest=os.environ.get('VOICE_TELEMETRY_TOKEN_SHA256','')
    if os.environ.get('VOICE_TELEMETRY_ENABLED')!='1' or not digest or not auth.startswith('Bearer ') or not hmac.compare_digest(hashlib.sha256(auth[7:].encode()).hexdigest(),digest):
        return JsonResponse({'ok':False},status=403)
    try:
        if len(request.body)>2048:raise ValueError()
        data=json.loads(request.body)
        if not isinstance(data,dict) or set(data)-{'assistant','state','prospect_id'}:raise ValueError()
        slug,state=data['assistant'],data['state'];p=data.get('prospect_id')
        a=next((a for a in _roster() if a['id']==slug),None)
        if not a or state not in dict(PhoneAssistantProfile.STATE):raise ValueError()
        if state=='calling' and (type(p) is not int or not PhoneAssistantProspect.objects.filter(pk=p,assistant=slug,contact_permission=True,do_not_contact=False).exclude(consent_source='').exists()):
            return JsonResponse({'ok':False,'error':'consent_or_target_missing'},status=409)
    except (ValueError,TypeError,KeyError,UnicodeDecodeError):
        return JsonResponse({'ok':False},status=400)
    with transaction.atomic():
        profile,_=PhoneAssistantProfile.objects.select_for_update().get_or_create(slug=slug,defaults={'name':a['name'],'role':a['role']})
        now=timezone.now()
        if profile.runtime_state!=state or not profile.state_since or not profile.heartbeat_at or profile.heartbeat_at<now-timedelta(seconds=45):profile.state_since=now
        profile.runtime_state=state;profile.heartbeat_at=now;profile.save(update_fields=['runtime_state','heartbeat_at','state_since'])
    return JsonResponse({'ok':True})

@login_required
@never_cache
@require_http_methods(['GET','POST'])
def assistant_content_library(request):
    if not _owner(request.user):raise PermissionDenied
    error=''
    if request.method=='POST':
        pk=request.POST.get('id','')
        if pk and not pk.isdecimal():error='شناسهٔ محتوا معتبر نیست.'
        else:
            with transaction.atomic():
                obj=get_object_or_404(PhoneAssistantOutboundContent.objects.select_for_update(),pk=int(pk)) if pk else PhoneAssistantOutboundContent()
                obj.title=request.POST.get('title','').strip();obj.kind=request.POST.get('kind','website');obj.url=request.POST.get('url','').strip();obj.body=request.POST.get('body','').strip()
                obj.sms_allowed=request.POST.get('sms_allowed')=='yes';obj.whatsapp_allowed=request.POST.get('whatsapp_allowed')=='yes'
                obj.whatsapp_template=request.POST.get('whatsapp_template','').strip();obj.approved=request.POST.get('approved')=='yes';obj.updated_by=request.user
                try:
                    obj.full_clean();obj.save();_audit(request,'content',obj)
                    return redirect('phone_assistant_content_library')
                except (ValidationError,ValueError):error='عنوان، نوع، لینک عمومی امن و متن محتوا را بررسی کنید.'
    return render(request,'core/phone_assistant_content_library.html',{'contents':PhoneAssistantOutboundContent.objects.all(),'kinds':PhoneAssistantOutboundContent.KINDS,'error':error})
