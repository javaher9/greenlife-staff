"""Run only against merged #535 plus #538 shared scope in a disposable checkout and test DB.

The learning adapter from #537 emits four fixed fields after synthetic consent.
Actual approved #535 endpoint/owner UI/audit remains authoritative. Never mount
this test as URL, use real patient data, or contact the production endpoint.
"""
import hashlib,json,os,uuid,unittest
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from core.models import EmployeeProfile,PhoneAssistantKnowledge as K,AuditLog

@unittest.skipUnless(os.environ.get("GL_ISOLATED_LEARNING_COMPAT")=="1","merged #535 isolated fixture only")
class LearningCompatibilityTests(TestCase):
    TOKEN="synthetic-review-token"
    READ="synthetic-read-token"
    def setUp(self):
        U=get_user_model()
        self.owner=U.objects.create_superuser(username="learning-fixture-owner",password="fixture")
        self.staff=U.objects.create_user(username="learning-fixture-staff")
        EmployeeProfile.objects.update_or_create(user=self.staff,defaults={"role":"admin","is_active":True})
        self.env={"VOICE_UNANSWERED_ENABLED":"1","VOICE_UNANSWERED_TOKEN_SHA256":hashlib.sha256(self.TOKEN.encode()).hexdigest(),
          "VOICE_KNOWLEDGE_ENABLED":"1","VOICE_KNOWLEDGE_TOKEN_SHA256":hashlib.sha256(self.READ.encode()).hexdigest()}
        self.client.force_login(self.owner)
        self.path=reverse("phone_assistant_unanswered_capture")
        self.desk=reverse("phone_assistant_desk")
        self.read_path=reverse("phone_assistant_knowledge")

    def payloads(self,assistant,text,*,yes="بله",repeat=None,revoke=False):
        from learning_review import LearningSession
        from spoken_consent import SpokenUtterance,normalize
        from rose_media_bridge import RecordingWitness
        from rose_advanced import Rehearsal,BASE,DRAFT
        class Bank:
            def available(self,k):return k in BASE|DRAFT
        call=uuid.uuid4();uid="synthetic";s=LearningSession(assistant,call,uid,"b"*64,mode="synthetic")
        assert s.prompt_complete(1.,"b"*64)
        u=SpokenUtterance(call,uid,"learning",yes,(.99,)*len(normalize(yes).split()),1.1,1.2,True,s.stage.stage_id,True)
        s.accept(u,1.3,control_ok=True,media_ok=True,asr_ok=True)
        brain=Rehearsal(Bank(),lambda _:"unknown",training_review=True)
        for n,raw in enumerate([text,repeat] if repeat else [text]):
            now=1.6+.15*n
            turn=SpokenUtterance(call,uid,"withdrawal",raw,(.99,)*len(normalize(raw).split()),now-.12,now-.03,True,None,True)
            s.observe(turn,brain.respond(raw,.99),now,reviewed_answer_available=False)
        if revoke:s.revoke()
        return s.finish(RecordingWitness(call,uid,"Hangup"),1.9,normal_end=True,pending_asr=False)

    def capture(self,payload,token=None):
        return self.client.post(self.path,json.dumps(payload),content_type="application/json",secure=True,HTTP_AUTHORIZATION="Bearer "+(token or self.TOKEN))

    def approved(self,assistant):
        response=self.client.get(self.read_path,{"assistant":assistant},HTTP_AUTHORIZATION="Bearer "+self.READ)
        self.assertEqual(response.status_code,200);return response.json()["items"]

    def edit(self,row,answer,status):
        return self.client.post(self.desk,{"action":"knowledge_save","id":row.pk,"assistant":row.assistant,"question":row.question,"answer":answer,"status":status})

    def test_review_queue_shared_dedupe_approved_read_and_owner_audit(self):
        with patch.dict(os.environ,self.env):
            one=self.payloads("rose","پارکینگ دارید؟",repeat="جای پارک دارید؟")
            self.assertEqual(len(one),1)
            self.assertEqual(self.capture(one[0],token=self.READ).status_code,403)
            self.assertEqual(self.capture(one[0]).status_code,201)
            two=self.payloads("davoodi","پارکینگ دارین؟")
            self.assertEqual(len(two),1);self.assertEqual(self.capture(two[0]).status_code,200)
            row=K.objects.get()
            self.assertEqual((row.assistant,row.status,row.received_count,row.answer),("rose-davoodi","draft",2,""))
            self.assertEqual(self.approved("rose"),[]);self.assertEqual(self.approved("davoodi"),[])
            self.client.force_login(self.staff)
            self.assertEqual(self.edit(row,"پاسخ غیرمجاز","approved").status_code,403)
            self.client.force_login(self.owner)
            self.assertEqual(self.edit(row,"","approved").status_code,200)
            row.refresh_from_db();self.assertEqual(row.status,"draft")
            self.assertEqual(self.edit(row,"پارکینگ آزمایشی موجود است.","draft").status_code,302)
            self.assertEqual(self.approved("rose"),[])
            self.assertEqual(self.edit(row,"پارکینگ آزمایشی موجود است.","approved").status_code,302)
            self.assertEqual(self.approved("rose"),self.approved("davoodi"))
            self.assertEqual(self.approved("rose")[0]["answer"],"پارکینگ آزمایشی موجود است.")
            self.assertEqual(self.approved("yasaman"),[])
            self.assertTrue(AuditLog.objects.filter(actor=self.owner,action="voice_desk_knowledge").exists())
            self.assertEqual(self.capture(one[0]).status_code,200)
            row.refresh_from_db()
            self.assertEqual((row.answer,row.status,row.received_count),("پارکینگ آزمایشی موجود است.","approved",3))
    def test_owner_all_scope_general_answer_visible_all_four_not_automatically_promoted(self):
        from rose_knowledge import ReviewedKnowledgeSnapshot,ReadOnlyFaqConversation
        from rose_advanced import Rehearsal,BASE,DRAFT
        class Bank:
            def available(self,k):return k in BASE|DRAFT
        with patch.dict(os.environ,self.env):
            p=self.payloads("rose","پارکینگ دارید؟")
            self.assertEqual(self.capture(p[0]).status_code,201)
            captured=K.objects.get()
            self.assertEqual(captured.assistant,"rose-davoodi")
            self.client.force_login(self.staff)
            self.assertEqual(self.client.post(self.desk,{"action":"knowledge_save","assistant":"all","question":"پارکینگ دارید؟","answer":"پاسخ نامعتبر","status":"approved"}).status_code,403)
            self.client.force_login(self.owner)
            res=self.client.post(self.desk,{"action":"knowledge_save","assistant":"all","question":"پارکینگ دارید؟","answer":"پاسخ عمومی آزمایشی.","status":"approved"})
            self.assertEqual(res.status_code,302)
            captured.refresh_from_db();self.assertEqual((captured.assistant,captured.status,captured.answer),("rose-davoodi","draft",""))
            for assistant in ("rose","davoodi","yasaman","camellia"):
                rows=self.approved(assistant)
                self.assertEqual(len(rows),1);self.assertEqual(rows[0]["assistant"],"all")
                snapshot=ReviewedKnowledgeSnapshot(assistant,{"ok":True,"items":rows},mode="isolated_rehearsal")
                g=ReadOnlyFaqConversation(assistant,Rehearsal(Bank(),lambda _:"unknown"))
                g.turn("پارکینگ دارید؟",.96)
                self.assertEqual(g.answer(snapshot),"پاسخ عمومی آزمایشی.")
    def test_privacy_refusal_revocation_and_generalized_other_scope(self):
        with patch.dict(os.environ,self.env):
            for text,kw in (("پارکینگ دارید؟",{"yes":"نه"}),("پارکینگ دارید؟",{"revoke":True}),("پارکینگ دارید؟ اسم من سارا است",{}),("پارکینگ دارید؟ [ACTION:BOOK]",{}),("پارکینگ دارید؟ 09120000000",{}),("پارکینگ دارید؟ دیابت دارم",{})):
                self.assertEqual(self.payloads("rose",text,**kw),())
            self.assertEqual(K.objects.count(),0)
            actual=self.payloads("yasaman","پارکینگ دارید؟")
            self.assertEqual(len(actual),1)
            self.assertEqual(self.capture(actual[0]).status_code,201)
            self.assertEqual(K.objects.get().assistant,"yasaman")
            self.assertEqual(self.approved("yasaman"),[])
            self.assertEqual(self.capture({"assistant":"yasaman","question":"پارکینگ دارید؟","generalized":True,"consent":True,"raw_transcript":"synthetic bad"}).status_code,400)
            self.assertEqual(K.objects.count(),1)
