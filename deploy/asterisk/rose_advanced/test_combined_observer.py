import base64, hashlib, shutil, tempfile, unittest, uuid
from pathlib import Path
from combined_media_observer import CombinedObserver
from recording_v2 import RecordingSessionV2, NOTICE_SHA, WITHDRAWAL_SHA
from recording_vault_v2 import PrivateRecordingVault, AuthenticatedOwner, AccessDenied
from rose_media_bridge import RecordingWitness
from spoken_consent import SpokenConsentStage, SpokenUtterance
from live_media_relay import Relay, Denied
from live_audiosocket_adapter import mix

# Transport fixture only, not speech or a real call.
PROMPT=hashlib.sha256(b"synthetic listen prompt fixture").hexdigest()
PCM1=b"\x01\x01"*160;PCM2=b"\x02\x02"*160
FLAGS=dict(control_ok=True,media_ok=True,asr_ok=True)

class Tests(unittest.TestCase):
    def setUp(self):
        self.uuid=uuid.uuid4();self.uid="local-test-leg";self.now=1.0
        self.tmp=tempfile.TemporaryDirectory();path=Path(self.tmp.name);path.chmod(0o700)
        self.owner=AuthenticatedOwner("42",object())
        self.vault=PrivateRecordingVault(path,b"x"*32,lambda actor,*_:actor is self.owner,mode="synthetic",clock=lambda:100)
        self.relay=Relay(enabled=True,now=lambda:self.now)
        self.record=RecordingSessionV2(self.uuid,self.uid,True,mode="synthetic")
        self.ob=CombinedObserver(self.record,self.relay,"rose",mode="synthetic",listen_prompt_sha=PROMPT)
    def tearDown(self):self.tmp.cleanup()
    def utter(self,stage,text="بله",start=1.5,end=2.0,aim=None):
        return SpokenUtterance(self.uuid,self.uid,aim or stage.purpose,text,tuple([1.0]*len(text.split())),start,end,True,stage.stage_id if stage else None,True)
    def grant_record(self,answer="بله"):
        self.record.begin_offer()
        self.record.withdrawal_notice_complete(WITHDRAWAL_SHA);self.record.prompt_complete(NOTICE_SHA,1.0)
        response=self.record.accept_response(self.utter(self.record.stage,answer),2.1,control_ok=True,media_ok=True,independent_asr_ok=True)
        return response.recording
    def listen_receipt(self,prompt=PROMPT,aim="listen",identity=None,answer="بله"):
        stage=SpokenConsentStage(identity or self.uuid,self.uid,aim,prompt)
        stage.prompt_completed(1.0,prompt)
        u=self.utter(stage,answer)
        if identity:
            u=SpokenUtterance(identity,self.uid,aim,answer,(1.,),1.5,2.0,True,stage.stage_id,True)
        return stage.decide(u,2.1).receipt
    def grant_listen(self):
        self.now=2.1
        self.assertTrue(self.ob.listen(self.listen_receipt(),self.now,**FLAGS))
        call=self.relay.available()[0]
        self.assertTrue(call["can_listen"]);self.assertFalse(call["can_join"])
        return call["call_id"],self.relay.connect(call["call_id"],"42","listen")["manager_key"]
    def frame(self):
        self.now+=.02;self.ob.heartbeat(self.now,**FLAGS)
        return self.ob.after_send(PCM1,PCM2,self.now)
    def test_no_permission_before_grant(self):
        self.assertEqual(self.frame(),(False,False))
        self.assertEqual(self.relay.available(),[])
        self.assertIsNone(self.record.recorder)
    def test_wrong_prompt_or_stale_crosscall_denies(self):
        r=self.listen_receipt(prompt=hashlib.sha256(b"wrong").hexdigest())
        self.assertFalse(self.ob.listen(r,2.1,**FLAGS))
        self.assertEqual(self.relay.available(),[])
    @unittest.skipUnless(shutil.which("ffmpeg"),"ffmpeg required")
    def test_combined_recording_and_listen_same_call_finish(self):
        self.assertEqual(self.grant_record(),"granted")
        call,key=self.grant_listen()
        for i in range(30):
            self.assertEqual(self.frame(),(True,True))
            frames=self.relay.manager_exchange(call,"42",key)["frames"]
            self.assertEqual([base64.b64decode(f) for f in frames],[mix(PCM1,PCM2)])
        result=self.ob.finish(RecordingWitness(self.uuid,self.uid,"Hangup"),self.now+.01,normal_end=True,pending_asr=False,vault=self.vault,owner_id="42")
        self.assertEqual(result.recording,"sealed")
        self.assertTrue(self.vault.read(self.owner,self.uuid).startswith(b"OggS"))
        with self.assertRaises(AccessDenied):self.vault.read(AuthenticatedOwner("43",object()),self.uuid)
        self.assertEqual(self.relay.available(),[])
        with self.assertRaises(Denied):self.relay.manager_exchange(call,"42",key)
    def test_record_decline_does_not_block_listen_or_conversation(self):
        self.assertEqual(self.grant_record("نه"),"declined")
        call,key=self.grant_listen()
        self.assertEqual(self.frame(),(False,True))
        self.assertEqual(len(self.relay.manager_exchange(call,"42",key)["frames"]),1)
        self.assertIsNone(self.record.recorder)
    def test_listening_decline_does_not_block_recording(self):
        self.assertEqual(self.grant_record(),"granted");self.now=2.1
        self.assertFalse(self.ob.listen(self.listen_receipt(answer="نه"),self.now,**FLAGS))
        self.assertEqual(self.frame(),(True,False));self.assertEqual(self.relay.available(),[])
    def test_record_and_listen_revoked_without_ending_call(self):
        self.assertEqual(self.grant_record(),"granted");call,key=self.grant_listen();self.frame()
        u=SpokenUtterance(self.uuid,self.uid,"withdrawal","ضبط نکنید",(1.,1.),2.11,2.12,True,None,True)
        self.now=2.14
        self.assertTrue(self.ob.observe(u,self.now))
        self.assertEqual(self.record.recorder.data,bytearray())
        self.assertEqual(self.relay.available(),[])
        self.assertEqual(self.frame(),(False,False))
    def test_ambiguous_control_revokes_both_and_drops_pending(self):
        self.assertEqual(self.grant_record(),"granted");call,key=self.grant_listen();self.frame()
        self.now+=.02;self.ob.heartbeat(self.now,control_ok=False,media_ok=True,asr_ok=True)
        self.assertEqual(self.relay.available(),[])
        self.assertEqual(self.record.recorder.data,bytearray())
        self.assertEqual(self.ob.after_send(PCM1,PCM2,self.now),(False,False))
    def test_reject_production_mode(self):
        with self.assertRaises(ValueError):
            CombinedObserver(self.record,self.relay,"rose",mode="production",listen_prompt_sha=PROMPT)
if __name__=="__main__":unittest.main()
