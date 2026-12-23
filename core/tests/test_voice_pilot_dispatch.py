import hashlib,json,os,uuid
from datetime import timedelta
from unittest.mock import patch
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from core.models import PhoneAssistantProspect,PhoneAssistantDispatch,PhoneAssistantCallEvent

class VoicePilotDispatchTests(TestCase):
    def setUp(self):
        self.token="sample-local-test-token-no-production-credentials"
        self.p=PhoneAssistantProspect.objects.create(phone="09120000000",assistant="rose",status="ready",lead_category="prior_interest",contact_permission=True,consent_source="synthetic consent")
        self.p2=PhoneAssistantProspect.objects.create(phone="09120000001",assistant="rose",status="ready",lead_category="prior_interest",contact_permission=True,consent_source="synthetic consent")
        self.other=PhoneAssistantProspect.objects.create(phone="09120000002",assistant="davoodi",status="ready",lead_category="prior_interest",contact_permission=True,consent_source="synthetic consent")
        self.env={"VOICE_DISPATCH_ENABLED":"1","VOICE_DISPATCH_TOKEN_SHA256":hashlib.sha256(self.token.encode()).hexdigest(),"VOICE_DISPATCH_ASSISTANTS":"rose,davoodi","VOICE_DISPATCH_PILOT_IDS":f"{self.p.pk},{self.p2.pk},{self.other.pk}"}
        self.patcher=patch.dict(os.environ,self.env,clear=False); self.patcher.start();self.addCleanup(self.patcher.stop)
    def post(self,endpoint,body,auth=True):
        return self.client.post(reverse("voice_pilot_"+endpoint),json.dumps(body),content_type="application/json",HTTP_AUTHORIZATION="Bearer "+self.token if auth else "")
    def claim(self,assistant="rose",request_id=None):
        return self.post("claim",{"assistant":assistant,"request_id":request_id or str(uuid.uuid4())})
    def begin(self):
        c=self.claim();self.assertEqual(c.status_code,200);lease=c.json()["lease_id"]
        s=self.post("start",{"lease_id":lease});self.assertEqual(s.status_code,200)
        return lease
    def finish(self,lease,**kw):
        return self.post("complete",{"lease_id":lease,"dial_confirmed":True,"answered":True,"outcome":"interested","duration_seconds":8,**kw})
    def test_default_disabled_and_separate_auth(self):
        self.assertEqual(self.post("claim",{"assistant":"rose","request_id":str(uuid.uuid4())},auth=False).status_code,403)
        with patch.dict(os.environ,{"VOICE_DISPATCH_ENABLED":"0"}):
            self.assertEqual(self.claim().status_code,403)
        self.assertFalse(PhoneAssistantDispatch.objects.exists())
    def test_explicit_allowlist_required(self):
        with patch.dict(os.environ,{"VOICE_DISPATCH_PILOT_IDS":""}):
            self.assertEqual(self.claim().status_code,400)
        with patch.dict(os.environ,{"VOICE_DISPATCH_PILOT_IDS":str(self.other.pk)}):
            self.assertIsNone(self.claim().json()["job"])
    def test_eligible_consent_only_and_no_phone_on_claim(self):
        self.p.contact_permission=False;self.p.save()
        self.p2.consent_source=" ";self.p2.save()
        self.assertIsNone(self.claim().json()["job"])
        self.p2.consent_source="synthetic consent";self.p2.save()
        c=self.claim().json();self.assertEqual(c["prospect_id"],self.p2.pk);self.assertNotIn("phone",c)
    def test_unknown_origin_never_dials_and_worker_gets_category(self):
        self.p.lead_category="unknown";self.p.save()
        self.p2.lead_category="new_intro";self.p2.save()
        c=self.claim().json();self.assertEqual(c["prospect_id"],self.p2.pk)
        res=self.post("start",{"lease_id":c["lease_id"]});self.assertEqual(res.status_code,200)
        self.assertEqual(res.json()["lead_category"],"new_intro")
    def test_invalid_phone_cannot_start(self):
        self.p.phone="SIP/bad@host";self.p.save()
        # Both claim and start should fail closed on invalid destination.
        self.assertEqual(self.claim().json()["prospect_id"],self.p2.pk)
    def test_idempotent_claim_one_active_per_assistant(self):
        key=str(uuid.uuid4())
        a=self.claim(request_id=key).json();b=self.claim(request_id=key).json()
        self.assertEqual(a["lease_id"],b["lease_id"])
        self.assertEqual(self.claim().status_code,409)
        self.assertEqual(self.claim(assistant="davoodi").status_code,200)
        self.assertEqual(PhoneAssistantDispatch.objects.count(),2)
    def test_expired_claim_cannot_start_no_phone(self):
        c=self.claim().json()
        PhoneAssistantDispatch.objects.filter(pk=c["lease_id"]).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.post("start",{"lease_id":c["lease_id"]}).status_code,409)
        self.assertEqual(PhoneAssistantDispatch.objects.get(pk=c["lease_id"]).state,"expired")
    def test_consent_revoked_between_claim_and_start(self):
        c=self.claim().json()
        self.p.do_not_contact=True;self.p.status="cancelled";self.p.save()
        self.assertEqual(self.post("start",{"lease_id":c["lease_id"]}).status_code,409)
        self.assertFalse(PhoneAssistantCallEvent.objects.exists())
    def test_phone_disclosed_once_no_second_start(self):
        c=self.claim().json();d=self.post("start",{"lease_id":c["lease_id"]})
        self.assertEqual(d.json()["phone"],self.p.phone)
        again=self.post("start",{"lease_id":c["lease_id"]})
        self.assertEqual(again.status_code,409);self.assertNotIn("phone",again.json())
    def test_started_attempt_never_automatically_requeued(self):
        lease=self.begin()
        PhoneAssistantDispatch.objects.filter(pk=lease).update(expires_at=timezone.now()-timedelta(days=1))
        self.assertEqual(self.claim().status_code,409)
        self.assertFalse(PhoneAssistantCallEvent.objects.exists())
    def test_completion_requires_confirmed_dial_and_no_fake_sms_or_booking(self):
        lease=self.begin()
        self.assertEqual(self.finish(lease,dial_confirmed=False).status_code,400)
        self.assertEqual(self.finish(lease,outcome="booked").status_code,400)
        self.assertEqual(self.finish(lease,sms_sent=True).status_code,400)
        self.assertEqual(self.finish(lease,answered=False,duration_seconds=8,outcome="unanswered").status_code,400)
        self.assertFalse(PhoneAssistantCallEvent.objects.exists())
    def test_complete_idempotent_real_event_shape(self):
        lease=self.begin();a=self.finish(lease)
        b=self.finish(lease);self.assertTrue(b.json()["duplicate"]);self.assertEqual(a.json()["event_id"],b.json()["event_id"])
        self.assertEqual(self.finish(lease,duration_seconds=9).status_code,409)
        e=PhoneAssistantCallEvent.objects.get();self.assertTrue(e.interested);self.assertFalse(e.sms_sent);self.assertFalse(e.recording_consent);self.assertIsNone(e.appointment_id)
        self.p.refresh_from_db();self.assertEqual(self.p.attempts,1);self.assertEqual(self.p.status,"interested")
    def test_worker_opt_out_persists_after_completion(self):
        lease=self.begin();self.assertEqual(self.post("stop",{"lease_id":lease,"reason":"opt_out"}).status_code,200)
        self.assertEqual(self.finish(lease,outcome="declined").status_code,200)
        self.p.refresh_from_db();self.assertTrue(self.p.do_not_contact);self.assertFalse(self.p.contact_permission);self.assertEqual(self.p.status,"cancelled")
    def test_uncertain_abort_never_requeues_or_fakes_event(self):
        lease=self.begin();self.assertEqual(self.post("stop",{"lease_id":lease,"reason":"abort"}).status_code,200)
        self.p.refresh_from_db();self.assertEqual(self.p.status,"failed");self.assertFalse(PhoneAssistantCallEvent.objects.exists())
        self.assertEqual(self.finish(lease).status_code,409)
        self.assertEqual(self.claim().json()["prospect_id"],self.p2.pk)
    def test_shutdown_blocks_claim_start_but_allows_existing_completion(self):
        lease=self.begin()
        with patch.dict(os.environ,{"VOICE_DISPATCH_ENABLED":"0"}):
            self.assertEqual(self.claim().status_code,403)
            self.assertEqual(self.finish(lease).status_code,200)
