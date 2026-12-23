"""Opt-in pilot control plane. No endpoint dials, sends SMS, books, or records."""
import hashlib
import hmac
import json
import os
import re
import uuid
from datetime import timedelta
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from .models import PhoneAssistantProspect, PhoneAssistantCallEvent, PhoneAssistantDispatch

def response(status=200, **data):
    return JsonResponse(data, status=status)

def enabled():
    return os.environ.get("VOICE_DISPATCH_ENABLED") == "1"

def auth(request):
    digest = os.environ.get("VOICE_DISPATCH_TOKEN_SHA256", "")
    header = request.headers.get("Authorization", "")
    return len(digest) == 64 and header.startswith("Bearer ") and 39 <= len(header) <= 512 and hmac.compare_digest(
        hashlib.sha256(header[7:].encode()).hexdigest(), digest
    )

def payload(request, fields):
    if request.content_type != "application/json" or len(request.body) > 2048:
        raise ValueError()
    data = json.loads(request.body)
    if not isinstance(data, dict) or set(data) != fields:
        raise ValueError()
    return data

def uid(value):
    if not isinstance(value, str):
        raise ValueError()
    return uuid.UUID(value)

def pilot_ids():
    raw = os.environ.get("VOICE_DISPATCH_PILOT_IDS", "")
    ids = raw.split(",")
    if not raw or len(ids) > 50 or any(not x.isdecimal() or int(x) <= 0 for x in ids):
        return []
    return [int(x) for x in ids]

def allowed_assistant(slug):
    return isinstance(slug, str) and slug in {"rose", "davoodi"} and slug in os.environ.get("VOICE_DISPATCH_ASSISTANTS", "").split(",")

def permitted(p):
    return p.pk in pilot_ids() and allowed_assistant(p.assistant) and p.lead_category in {"prior_interest","new_intro"} and p.contact_permission and not p.do_not_contact and bool(p.consent_source.strip()) and bool(re.fullmatch(r"09[0-9]{9}",p.phone))

def claim_data(d):
    return {"ok": True, "lease_id": str(d.pk), "prospect_id": d.prospect_id, "expires_at": d.expires_at.isoformat(), "state": d.state}

@csrf_exempt
@never_cache
@require_POST
def voice_pilot_claim(request):
    if not enabled() or not auth(request):
        return response(403, ok=False)
    try:
        data = payload(request, {"assistant", "request_id"})
        slug, request_id = data["assistant"], uid(data["request_id"])
        if not allowed_assistant(slug) or not pilot_ids(): raise ValueError()
    except (ValueError, TypeError, UnicodeDecodeError):
        return response(400, ok=False)
    try:
        with transaction.atomic():
            now = timezone.now()
            # Expired undialed claims may be released; a started attempt is never auto-requeued.
            PhoneAssistantDispatch.objects.filter(state="claimed", expires_at__lte=now).update(state="expired")
            previous = PhoneAssistantDispatch.objects.filter(request_id=request_id).first()
            if previous:
                if previous.assistant != slug or previous.state != "claimed": return response(409, ok=False)
                p = PhoneAssistantProspect.objects.select_for_update().defer("recording_data").get(pk=previous.prospect_id)
                if not permitted(p) or p.status != "ready" or p.attempts != 0: return response(409, ok=False)
                return response(**claim_data(previous))
            if PhoneAssistantDispatch.objects.filter(assistant=slug, state__in=["claimed","started"]).exists():
                return response(409, ok=False, error="assistant_busy")
            p = (PhoneAssistantProspect.objects.select_for_update()
                 .filter(pk__in=pilot_ids(), assistant=slug, lead_category__in=["prior_interest","new_intro"], contact_permission=True, do_not_contact=False, status="ready", attempts=0)
                 .filter(consent_source__regex=r"\S",phone__regex=r"^09[0-9]{9}$").exclude(dispatches__state__in=["claimed","started"]).defer("recording_data").order_by("pk").first())
            if not p or not permitted(p): return response(200, ok=True, job=None)
            d = PhoneAssistantDispatch.objects.create(request_id=request_id,prospect=p,assistant=slug,expires_at=now+timedelta(seconds=60))
            return response(**claim_data(d))
    except IntegrityError:
        # Unique active constraints guarantee no second claim under a race.
        return response(409, ok=False)

@csrf_exempt
@never_cache
@require_POST
def voice_pilot_start(request):
    if not enabled() or not auth(request):return response(403,ok=False)
    try: lease_id=uid(payload(request,{"lease_id"})["lease_id"])
    except (ValueError,TypeError,UnicodeDecodeError):return response(400,ok=False)
    with transaction.atomic():
        d=PhoneAssistantDispatch.objects.select_for_update().filter(pk=lease_id).first()
        if not d or d.state!="claimed":return response(409,ok=False)
        p=PhoneAssistantProspect.objects.select_for_update().defer("recording_data").get(pk=d.prospect_id)
        now=timezone.now()
        if d.expires_at<=now or not permitted(p) or p.assistant!=d.assistant or p.status!="ready" or p.attempts!=0:
            d.state="expired" if d.expires_at<=now else "aborted"
            d.save(update_fields=["state"])
            return response(409,ok=False,error="not_eligible")
        # Phone is returned only ONCE, after a second consent check. Losing the response
        # cannot cause an automatic redial: started jobs need explicit reconciliation.
        d.state="started";d.started_at=now;d.save(update_fields=["state","started_at"])
        p.status="calling";p.save(update_fields=["status","updated_at"])
        return response(ok=True,lease_id=str(d.pk),phone=p.phone,assistant=d.assistant,lead_category=p.lead_category)

@csrf_exempt
@never_cache
@require_POST
def voice_pilot_complete(request):
    if not auth(request):return response(403,ok=False)
    try:
        data=payload(request,{"lease_id","dial_confirmed","answered","outcome","duration_seconds"})
        lease_id=uid(data["lease_id"]); answered=data["answered"]; outcome=data["outcome"]; duration=data["duration_seconds"]
        if data["dial_confirmed"] is not True or type(answered) is not bool or type(duration) is not int or not 0<=duration<=600:raise ValueError()
        if not isinstance(outcome,str) or (not answered and (outcome!="unanswered" or duration!=0)) or (answered and outcome not in {"declined","interested","review"}):raise ValueError()
    except (ValueError,TypeError,UnicodeDecodeError):return response(400,ok=False)
    with transaction.atomic():
        d=PhoneAssistantDispatch.objects.select_for_update().filter(pk=lease_id).first()
        if not d:return response(409,ok=False)
        if d.state=="completed":
            event=d.event
            if event and d.outcome==outcome and event.answered==answered and event.duration_seconds==duration:return response(ok=True,duplicate=True,event_id=str(event.call_id))
            return response(409,ok=False)
        if d.state!="started" or not d.started_at:return response(409,ok=False)
        p=PhoneAssistantProspect.objects.select_for_update().defer("recording_data").get(pk=d.prospect_id)
        event=PhoneAssistantCallEvent.objects.create(call_id=d.pk,prospect=p,assistant=d.assistant,occurred_at=d.started_at,answered=answered,interested=(answered and outcome=="interested"),duration_seconds=duration)
        p.attempts+=1; p.duration_seconds=duration
        if p.do_not_contact or not p.contact_permission:p.status="cancelled"
        else:p.status=outcome
        p.save(update_fields=["attempts","duration_seconds","status","updated_at"])
        d.state="completed";d.event=event;d.outcome=outcome;d.completed_at=timezone.now();d.save(update_fields=["state","event","outcome","completed_at"])
        return response(ok=True,event_id=str(event.call_id),duplicate=False)

@csrf_exempt
@never_cache
@require_POST
def voice_pilot_stop(request):
    if not auth(request):return response(403,ok=False)
    try:
        data=payload(request,{"lease_id","reason"})
        lease_id=uid(data["lease_id"]);reason=data["reason"]
        if reason not in ("opt_out","abort"):raise ValueError()
    except (ValueError,TypeError,UnicodeDecodeError):return response(400,ok=False)
    with transaction.atomic():
        d=PhoneAssistantDispatch.objects.select_for_update().filter(pk=lease_id).first()
        if not d or d.state not in ("claimed","started"):return response(409,ok=False)
        p=PhoneAssistantProspect.objects.select_for_update().defer("recording_data").get(pk=d.prospect_id)
        if reason=="opt_out":
            if d.state!="started":return response(409,ok=False)
            p.do_not_contact=True;p.contact_permission=False;p.status="cancelled"
            p.save(update_fields=["do_not_contact","contact_permission","status","updated_at"])
            # Leave started lease open so an actual completed call can be accounted for.
        else:
            d.state="aborted";d.completed_at=timezone.now();d.save(update_fields=["state","completed_at"])
            if not p.do_not_contact:p.status="failed" # never automatically retry an uncertain attempt
            p.save(update_fields=["status","updated_at"])
        return response(ok=True)
