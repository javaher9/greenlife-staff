import unittest,uuid
from spoken_consent import *
from rose_media_bridge import ConsentRecorder,RecordingWitness,ZERO
class ConsentTests(unittest.TestCase):
 def setUp(self):
  self.call=uuid.uuid4();self.leg="fixture-leg";self.sha="a"*64
 def stage(self,purpose="record",sha=None):
  st=SpokenConsentStage(self.call,self.leg,purpose,sha or self.sha)
  self.assertTrue(st.prompt_completed(10.0,sha or self.sha));return st
 def utter(self,stage,text="بله",conf=(1.0,),**kw):
  data=dict(call_uuid=self.call,uniqueid=self.leg,purpose=stage.purpose,stage_id=stage.stage_id,
            text=text,word_confidences=conf,started_at=10.1,ended_at=10.7,speech_detected=True,single_remote_turn_verified=True)
  data.update(kw);return SpokenUtterance(**data)
 def grant(self,purpose="record",sha=None):
  st=self.stage(purpose,sha);d=st.decide(self.utter(st),10.8);self.assertEqual(d.status,"granted");return d.receipt
 def test_exact_scoped_positive(self):
  for text,conf in [("بله",(1.,)),("آره",(.94,)),("بله، اجازه می‌دم",(1.,.99,.98,.97))]:
   st=self.stage();d=st.decide(self.utter(st,text,conf),10.8)
   self.assertEqual(d.status,"granted")
 def test_refusal_even_low_confidence(self):
  for text,conf in [("نه",(.31,)),("خیر",(.2,)),("بله ولی نه",(1.,1.,1.)),("ضبط نکنین",(.82,.74))]:
   st=self.stage();d=st.decide(self.utter(st,text,conf),10.8)
   self.assertEqual(d.status,"declined");self.assertIsNone(d.receipt)
 def test_ambiguity_and_extra_words_fail_closed(self):
  for text,conf in [("",()),("بله بفرمایید پسا",(1.,1.,.4)),("بله شاید",(1.,1.)),
                    ("نمی دونم شاید",(1.,1.,1.)),("بله آقا",(1.,1.)),("بله",(.89,)),
                    ("بله",(float("nan"),)),("بله",(1.,1.)),("بله",())]:
   st=self.stage();d=st.decide(self.utter(st,text,conf),10.8)
   self.assertNotEqual(d.status,"granted");self.assertIsNone(d.receipt)
 def test_unverified_background_or_overlap_never_grants(self):
  st=self.stage();d=st.decide(self.utter(st,single_remote_turn_verified=False),10.8)
  self.assertEqual(d.status,"unclear");self.assertIsNone(d.receipt)
 def test_exact_prompt_and_fresh_audio(self):
  st=SpokenConsentStage(self.call,self.leg,"record",self.sha)
  self.assertFalse(st.prompt_completed(10,"b"*64))
  self.assertEqual(st.decide(self.utter(st),10.8).status,"unclear")
  for overrides in [dict(started_at=9.9),dict(started_at=10.0),dict(ended_at=10.9),dict(stage_id=uuid.uuid4()),dict(uniqueid="different"),
                    dict(call_uuid=uuid.uuid4()),dict(purpose="listen")]:
   st=self.stage();self.assertEqual(st.decide(self.utter(st,**overrides),10.8).status,"unclear")
 def test_no_reuse_or_expired_receipt(self):
  st=self.stage();d=st.decide(self.utter(st),10.8)
  self.assertEqual(st.decide(self.utter(st),10.8).status,"unclear")
  r=d.receipt
  self.assertFalse(r.consume(self.call.bytes,10.9,purpose="join",uniqueid=self.leg,prompt_sha=self.sha))
  self.assertTrue(r.consume(self.call.bytes,10.9,purpose="record",uniqueid=self.leg,prompt_sha=self.sha))
  self.assertFalse(r.consume(self.call.bytes,11.0,purpose="record",uniqueid=self.leg,prompt_sha=self.sha))
  self.assertFalse(self.grant().consume(self.call.bytes,60.,purpose="record",uniqueid=self.leg,prompt_sha=self.sha))
 def test_listen_join_separate_and_announced(self):
  l=self.grant("listen");j=self.grant("join","b"*64)
  bridge=SpokenConsentReceipt(l,j,join_announced=True)
  self.assertTrue(bridge.consume(self.call.bytes,11.0))
  with self.assertRaises(ValueError):bridge.consume(self.call.bytes,11.1)
  self.assertFalse(SpokenConsentReceipt(self.grant("listen"),self.grant("join"),False).consume(self.call.bytes,11.0))
  with self.assertRaises(ValueError):SpokenConsentReceipt(self.grant("listen"),self.grant("record"),True)
 def test_spoken_record_no_dtmf_grant_and_no_preconsent_capture(self):
  rec=ConsentRecorder(self.call,self.leg,self.sha,lambda:True)
  self.assertFalse(rec.append(ZERO,ZERO))
  self.assertTrue(rec.event(RecordingWitness(self.call,self.leg,"prompt-completed",prompt_sha=self.sha)))
  self.assertFalse(rec.event(RecordingWitness(self.call,self.leg,"DTMFEnd","Received","1")))
  self.assertFalse(rec.grant_spoken(self.grant("listen"),10.9))
  self.assertTrue(rec.grant_spoken(self.grant("record"),10.9))
  self.assertTrue(rec.append(ZERO,ZERO))
  self.assertTrue(rec.event(RecordingWitness(self.call,self.leg,"Hangup")))
  self.assertTrue(rec.export_wav().startswith(b"RIFF"))
 def test_record_spoken_wrong_prompt_and_missing_prompt(self):
  rec=ConsentRecorder(self.call,self.leg,self.sha,lambda:True)
  self.assertFalse(rec.grant_spoken(self.grant(),11.0))
  rec.event(RecordingWitness(self.call,self.leg,"prompt-completed",prompt_sha=self.sha))
  self.assertFalse(rec.grant_spoken(self.grant("record","b"*64),11.0))
 def guard(self):
  g=SpokenPermissionGuard(self.call,self.leg);self.assertTrue(g.heartbeat(self.call,self.leg,10.,control_ok=True,media_ok=True,asr_monitor_ok=True));return g
 def test_guard_stop_during_join_and_record_erasures(self):
  g=self.guard();rec=ConsentRecorder(self.call,self.leg,self.sha,lambda:g.current(10.9))
  rec.event(RecordingWitness(self.call,self.leg,"prompt-completed",prompt_sha=self.sha))
  self.assertTrue(rec.grant_spoken(self.grant(),10.9));self.assertTrue(rec.append(ZERO,ZERO))
  # Stop can be detected independent of BotFrame/manager join.
  st=self.stage();self.assertFalse(g.observe(self.utter(st,"ضبط نکنین",(.75,.7),purpose="withdrawal",stage_id=None),10.8))
  self.assertFalse(rec.append(ZERO,ZERO));self.assertEqual(rec.data,b"");self.assertFalse(g.current(10.9))
 def test_guard_uncertain_speech_and_stale_control_fail_closed(self):
  g=self.guard();st=self.stage()
  self.assertFalse(g.observe(self.utter(st,"",(),speech_detected=True,purpose="withdrawal",stage_id=None),10.8))
  self.assertFalse(g.current(10.9))
  g=self.guard();self.assertFalse(g.current(11.1))
  self.assertFalse(g.heartbeat(self.call,self.leg,11.2,control_ok=True,media_ok=True,asr_monitor_ok=True))
 def test_guard_valid_nonwithdrawal_or_silence(self):
  g=self.guard();st=self.stage()
  self.assertTrue(g.observe(self.utter(st,"یه سوال دارم",(1.,1.,1.),purpose="withdrawal",stage_id=None),10.8))
  self.assertTrue(g.current(10.9))
  self.assertTrue(g.heartbeat(self.call,self.leg,10.95,control_ok=True,media_ok=True,asr_monitor_ok=True))
  self.assertTrue(g.observe(self.utter(st,"",(),speech_detected=False,purpose="withdrawal",stage_id=None,started_at=10.8,ended_at=10.98),10.99))
  self.assertTrue(g.current(11.0))
 def test_guard_invalid_or_contradictory_monitor_observation_revokes(self):
  st=self.stage()
  for text,conf,detected,verified in [("بله",(),False,True),("",(1.,),False,True),("",(),None,True),
      ("بله",(1.,),1,True),("بله",1.,True,True),("بله",[1.],True,True),
      ("بله",(),True,True),("",(),False,"unknown")]:
   with self.subTest(text=text,conf=conf,detected=detected,verified=verified):
    g=self.guard()
    u=self.utter(st,text,conf,speech_detected=detected,single_remote_turn_verified=verified,purpose="withdrawal",stage_id=None)
    self.assertFalse(g.observe(u,10.8));self.assertFalse(g.current(10.9))
 def test_malformed_recording_offer_response_is_not_reused(self):
  from recording_v2 import RecordingSessionV2,NOTICE_SHA,WITHDRAWAL_SHA
  session=RecordingSessionV2(self.call,self.leg,True,mode="synthetic")
  session.begin_offer();session.withdrawal_notice_complete(WITHDRAWAL_SHA);session.prompt_complete(NOTICE_SHA,10.)
  flags=dict(control_ok=True,media_ok=True,independent_asr_ok=True)
  self.assertEqual(session.accept_response(self.utter(session.stage,None,()),10.8,**flags).recording,"unclear")
  self.assertEqual(session.accept_response(self.utter(session.stage),10.8,**flags).recording,"unclear")
  self.assertIsNone(session.recorder)
 def test_recording_malformed_text_disables_capture_without_exception(self):
  from recording_v2 import RecordingSessionV2,NOTICE_SHA,WITHDRAWAL_SHA
  session=RecordingSessionV2(self.call,self.leg,True,mode="synthetic")
  session.begin_offer();session.withdrawal_notice_complete(WITHDRAWAL_SHA);session.prompt_complete(NOTICE_SHA,10.)
  self.assertEqual(session.accept_response(self.utter(session.stage),10.8,control_ok=True,media_ok=True,independent_asr_ok=True).recording,"granted")
  self.assertTrue(session.after_send(ZERO,ZERO,10.9))
  outcome=session.observe(self.utter(self.stage(),None,(),purpose="withdrawal",stage_id=None,started_at=10.9,ended_at=11.),11.1)
  self.assertTrue(outcome.continue_conversation);self.assertEqual(outcome.recording,"revoked")
  self.assertEqual(session.recorder.data,bytearray());self.assertFalse(session.after_send(ZERO,ZERO,11.2))
if __name__=="__main__":unittest.main()
