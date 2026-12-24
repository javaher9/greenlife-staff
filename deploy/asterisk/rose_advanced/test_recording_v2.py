import os,tempfile,unittest,uuid,shutil
from pathlib import Path
from recording_v2 import RecordingSessionV2,NOTICE_SHA,WITHDRAWAL_SHA,stop_conversation
from recording_vault_v2 import PrivateRecordingVault,AuthenticatedOwner,AccessDenied
from rose_media_bridge import RecordingWitness
from spoken_consent import SpokenUtterance
from rose_advanced import Rehearsal
class Bank:
    def available(self,k):return True
class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.p=Path(self.tmp.name);self.p.chmod(0o700)
        self.time=100.0;self.events=[];self.owner=AuthenticatedOwner("owner",object())
        self.vault=PrivateRecordingVault(self.p,b"x"*32,lambda actor,call,op,owner:actor is self.owner,
            retention_seconds=10,mode="synthetic",clock=lambda:self.time,audit=lambda event,cid:self.events.append(event))
        self.cid=uuid.uuid4();self.uid="synthetic-local-uniqueid"
    def tearDown(self):self.tmp.cleanup()
    def session(self,mode="synthetic",allowed=True):
        s=RecordingSessionV2(self.cid,self.uid,allowed,mode=mode)
        s.begin_offer()
        return s
    def offer(self):
        s=self.session();self.assertTrue(s.withdrawal_notice_complete(WITHDRAWAL_SHA));self.assertTrue(s.prompt_complete(NOTICE_SHA,1.0));return s
    def utter(self,s,text="بله",confidence=(1.0,),verified=True,purpose="record",start=1.5,end=2.0):
        return SpokenUtterance(self.cid,self.uid,purpose,text,confidence,start,end,True,s.stage.stage_id if purpose=="record" else None,verified)
    def response(self,s,text="بله",conf=(1.0,),verified=True):
        return s.accept_response(self.utter(s,text,conf,verified),2.1,control_ok=True,media_ok=True,independent_asr_ok=True)
    def grant(self):
        s=self.offer();self.assertEqual(self.response(s).recording,"granted");return s
    def frames(self,s):
        pcm=b"\0\0"*160
        for i in range(30):
            n=2.12+i*.02
            self.assertTrue(s.heartbeat(n,control_ok=True,media_ok=True,independent_asr_ok=True))
            self.assertTrue(s.after_send(pcm,pcm,n))
    def finish(self,s,**opts):
        return s.finish(RecordingWitness(self.cid,self.uid,"Hangup"),2.8,normal_end=opts.get("normal",True),
            pending_asr=opts.get("pending",False),vault=self.vault,owner_id="owner")
    def test_default_disabled_and_no_prior_conversation_permission(self):
        for mode,allowed in (("disabled",True),("synthetic",False)):
            s=self.session(mode,allowed)
            self.assertIsNone(s.stage);self.assertIsNone(s.recorder)
            self.assertFalse(s.after_send(b"\0"*320,b"\0"*320,2.0))
        with self.assertRaises(ValueError):self.session("real",True)
        with self.assertRaises(ValueError):PrivateRecordingVault(self.p,b"x"*32,lambda *a:True,mode="real")
    def test_record_refusal_unclear_continue_ordinary_faq(self):
        for text,conf in (("نه",(1.0,)),("ضبط نکنید",(1.0,1.0)),("شاید",(1.0,)),("بله فرصت دارم",(1.0,1.0,1.0))):
            ordinary=Rehearsal(Bank(),lambda _:"unknown",training_review=True)
            self.assertEqual(ordinary.respond("بله",1).clip,"intro")
            s=self.offer();d=self.response(s,text,conf)
            self.assertIn(d.recording,{"declined","unclear"})
            self.assertTrue(d.continue_conversation);self.assertTrue(d.consume_as_recording_response)
            self.assertIsNone(s.recorder);self.assertFalse(ordinary.ended)
            # The recording response is not forwarded to the ordinary "no" handler.
            price=ordinary.respond("قیمت چنده",1)
            self.assertEqual(price.clip,"price_initial");self.assertFalse(ordinary.ended)
            self.assertEqual(list(self.p.iterdir()),[])
    def test_record_refusal_not_global_stop_and_explicit_call_stop(self):
        self.assertFalse(stop_conversation("ضبط نکنید"));self.assertFalse(stop_conversation("ضبط رو قطع کنید"))
        self.assertTrue(stop_conversation("تماس رو قطع کنید"))
        s=self.offer();d=self.response(s,"تماس رو قطع کنید",(1.,1.,1.,1.))
        self.assertFalse(d.continue_conversation);self.assertIsNone(s.recorder)
    def test_negated_hangup_and_connection_check_do_not_end_call(self):
        for text in ("تماس رو قطع نکنید","لطفا مکالمه را قطع نکنید","تماس قطع شد؟","قطع نکن"):
            with self.subTest(text=text):
                self.assertFalse(stop_conversation(text))
                s=self.offer();d=self.response(s,text,tuple(1. for _ in text.split()))
                self.assertTrue(d.continue_conversation)
                self.assertNotEqual(d.recording,"granted")
                self.assertIsNone(s.recorder)
        for text in ("تماس رو قطع کنید","دیگه تماس نگیر","تماس رو قطع نکنید دیگه تماس نگیر"):
            self.assertTrue(stop_conversation(text))
    def test_no_early_or_unverified_remote_grant(self):
        s=self.session()
        d=s.accept_response(self.utter(s),2.1,control_ok=True,media_ok=True,independent_asr_ok=True)
        self.assertNotEqual(d.recording,"granted");self.assertIsNone(s.recorder)
        for verified,conf in ((False,(1.,)),(True,(.89,))):
            s=self.offer();self.assertNotEqual(self.response(s,conf=conf,verified=verified).recording,"granted")
            self.assertIsNone(s.recorder)
        s=self.offer()
        stale=self.utter(s,start=.2,end=.8)
        self.assertNotEqual(s.accept_response(stale,2.1,control_ok=True,media_ok=True,independent_asr_ok=True).recording,"granted")
        self.assertIsNone(s.recorder)
    def test_untrusted_control_no_grant(self):
        s=self.offer();d=s.accept_response(self.utter(s),2.1,control_ok=False,media_ok=True,independent_asr_ok=True)
        self.assertNotEqual(d.recording,"granted");self.assertIsNone(s.recorder);self.assertTrue(d.continue_conversation)
    @unittest.skipUnless(shutil.which("ffmpeg"),"ffmpeg unavailable")
    def test_opus_encrypted_owner_only_and_revocation(self):
        s=self.grant();self.assertEqual(list(self.p.iterdir()),[])
        self.frames(s);self.assertEqual(list(self.p.iterdir()),[])
        self.assertEqual(self.finish(s).recording,"sealed")
        path=next(self.p.glob("*.sealed"));self.assertEqual(path.stat().st_mode&0o777,0o600)
        raw=path.read_bytes();self.assertNotIn(b"OggS",raw);self.assertNotIn(b"owner",raw)
        with self.assertRaises(AccessDenied):self.vault.read(AuthenticatedOwner("other",object()),self.cid)
        with self.assertRaises(AccessDenied):self.vault.read(AuthenticatedOwner("owner",object()),self.cid)
        opus=self.vault.read(self.owner,self.cid);self.assertTrue(opus.startswith(b"OggS"));self.assertLess(len(opus),20000)
        s.revoke();self.assertFalse(path.exists())
        with self.assertRaises(AccessDenied):self.vault.read(self.owner,self.cid)
    def test_withdrawal_erases_and_continues_not_global_end(self):
        s=self.grant();self.frames(s);self.assertGreater(len(s.recorder.data),0)
        d=s.observe(self.utter(s,"ضبط نکنید",(1.,1.),purpose="withdrawal",start=2.6,end=2.72),2.75)
        self.assertEqual(d.recording,"revoked");self.assertTrue(d.continue_conversation)
        self.assertEqual(s.recorder.data,bytearray());self.assertFalse(s.after_send(b"\0"*320,b"\0"*320,2.76))
        self.assertEqual(self.finish(s).recording,"discarded");self.assertEqual(list(self.p.iterdir()),[])
    def test_ambiguous_midcall_erase_and_control_loss(self):
        s=self.grant();self.frames(s)
        d=s.observe(self.utter(s,"نامفهوم",(.5,),purpose="withdrawal",start=2.6,end=2.72),2.75)
        self.assertEqual(d.recording,"revoked");self.assertEqual(s.recorder.data,bytearray())
        s=self.grant();self.frames(s)
        self.assertFalse(s.after_send(b"\0"*320,b"\0"*320,4.0));self.assertEqual(s.recorder.data,bytearray())
    def test_incomplete_end_discards(self):
        for opts in ({"normal":False},{"pending":True}):
            s=self.grant();self.frames(s)
            self.assertEqual(self.finish(s,**opts).recording,"discarded");self.assertEqual(s.recorder.data,bytearray())
            self.assertEqual(list(self.p.iterdir()),[])
    def test_vault_retention_tamper_and_owner_delete(self):
        payload=b"OggS"+b"synthetic-fixture"
        self.vault.seal_synthetic(self.cid,"owner",payload)
        path=next(self.p.glob("*.sealed"))
        with self.assertRaises(AccessDenied):self.vault.delete(AuthenticatedOwner("owner",object()),self.cid)
        self.vault.delete(self.owner,self.cid);self.assertFalse(path.exists())
        self.vault.seal_synthetic(self.cid,"owner",payload);self.time=111.0
        self.assertEqual(self.vault.purge_expired(),1);self.assertFalse(path.exists())
        self.time=100;self.vault.seal_synthetic(self.cid,"owner",payload)
        data=bytearray(path.read_bytes());data[-1]^=1;path.write_bytes(data)
        with self.assertRaises(AccessDenied):self.vault.read(self.owner,self.cid)
    def test_duplicate_and_public_directory_fail_closed(self):
        self.vault.seal_synthetic(self.cid,"owner",b"OggSfixture")
        with self.assertRaises(AccessDenied):self.vault.seal_synthetic(self.cid,"owner",b"OggSfixture")
        self.p.chmod(0o755)
        with self.assertRaises(AccessDenied):self.vault.read(self.owner,self.cid)
        self.p.chmod(0o700)
if __name__=="__main__":unittest.main()
