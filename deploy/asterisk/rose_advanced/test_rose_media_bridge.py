import unittest,uuid,struct,time,shutil,subprocess,threading
from unittest.mock import patch
from types import SimpleNamespace
from rose_advanced import Decision
from rose_media_bridge import BotFrame,ConsentRecorder,RecordingWitness,FRAME,ZERO,upsample,MAX_UTTERANCE,DEFERRED_GAP
SAMPLE=struct.pack("<160h",*([1000]*160))
class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.call=uuid.uuid4();self.allowed=True
        self.r=ConsentRecorder(self.call,"chan-1","a"*64,lambda:self.allowed,max_seconds=1,consent_mode="dtmf_fixture")
    def evt(self,event,direction="",digit="",sha="",call=None,uid="chan-1"):
        return RecordingWitness(call or self.call,uid,event,direction,digit,sha)
    def give(self):
        self.assertTrue(self.r.event(self.evt("prompt-completed",sha="a"*64)))
        self.assertTrue(self.r.event(self.evt("DTMFEnd","Received","1")))
    def finish(self):
        self.assertTrue(self.r.event(self.evt("Hangup")))
    def test_no_audio_before_disclosure_and_consent(self):
        self.assertFalse(self.r.append(SAMPLE,SAMPLE))
        self.assertFalse(self.r.event(self.evt("DTMFEnd","Received","1")))
        self.assertFalse(self.r.event(self.evt("prompt-completed",sha="b"*64)))
        self.give();self.assertTrue(self.r.append(SAMPLE,SAMPLE));self.finish()
        self.assertTrue(self.r.export_wav().startswith(b"RIFF"));self.assertEqual(self.r.export_wav(),b"")
    def test_wrong_channel_and_sent_digit_denied(self):
        self.r.event(self.evt("prompt-completed",sha="a"*64))
        self.assertFalse(self.r.event(self.evt("DTMFEnd","Received","1",uid="wrong")))
        self.assertFalse(self.r.event(self.evt("DTMFEnd","Received","1",call=uuid.uuid4())))
        self.assertFalse(self.r.event(self.evt("DTMFEnd","Sent","1")))
        self.assertFalse(self.r.append(SAMPLE,SAMPLE))
    def test_recipient_withdrawal_erases_all_and_is_irreversible(self):
        self.give();self.r.append(SAMPLE,SAMPLE)
        self.assertTrue(self.r.event(self.evt("DTMFEnd","Received","2")))
        self.assertFalse(self.r.append(SAMPLE,SAMPLE))
        self.assertFalse(self.r.event(self.evt("DTMFEnd","Received","1")))
        self.assertEqual(self.r.export_wav(),b"")
    def test_permission_loss_stops_and_discards(self):
        self.give();self.r.append(SAMPLE,SAMPLE);self.allowed=False
        self.assertFalse(self.r.append(SAMPLE,SAMPLE));self.assertEqual(self.r.data,b"")
    def test_no_export_before_trusted_hangup(self):
        self.give();self.r.append(SAMPLE,SAMPLE)
        self.assertEqual(self.r.export_wav(),b"")
    @unittest.skipUnless(shutil.which('ffmpeg') and 'libopus' in subprocess.run(['ffmpeg','-hide_banner','-encoders'],capture_output=True,text=True).stdout, 'local ffmpeg/libopus not installed')
    def test_opus_memory_export_only_after_consent(self):
        self.give()
        for i in range(40):self.assertTrue(self.r.append(SAMPLE,ZERO))
        self.finish();out=self.r.export_ogg_opus()
        self.assertTrue(out.startswith(b"OggS"));self.assertLess(len(out),3000)
    def test_opus_encoder_unavailable_fails_closed(self):
        self.give();self.assertTrue(self.r.append(SAMPLE,ZERO));self.finish()
        with patch('rose_media_bridge.subprocess.run',side_effect=OSError('missing encoder')):
            self.assertEqual(self.r.export_ogg_opus(),b'')
        self.assertEqual(self.r.export_wav(),b'')
    def test_bound_fails_closed(self):
        self.give()
        for i in range(50):self.assertTrue(self.r.append(SAMPLE,SAMPLE))
        self.assertFalse(self.r.append(SAMPLE,SAMPLE));self.assertEqual(self.r.data,b"")
class Bank:
    def pcm(self,k):return b"\x01\x00"*160 if k else b""
class FakeAudio:
    def __init__(self,end=False):
        self.brain=SimpleNamespace(bank=Bank(),opening=lambda:Decision("start","greeting"),ended=False)
        self.turns=[];self.end=end
    def turn(self,pcm):
        self.turns.append(pcm)
        self.brain.ended=self.end
        return Decision("test","hello",self.end),b"\x02\x00"*160
class BridgeTests(unittest.TestCase):
    def test_nonblocking_frame_contract(self):
        audio=FakeAudio();bot=BotFrame(audio)
        try:
            self.assertEqual(bot(ZERO),audio.brain.bank.pcm("greeting"))
            self.assertEqual(bot(ZERO),ZERO)
            for _ in range(10):self.assertEqual(len(bot(SAMPLE)),FRAME)
            for _ in range(20):self.assertEqual(len(bot(ZERO)),FRAME)
            bot.pending.result(timeout=2)
            self.assertEqual(bot(ZERO),b"\x02\x00"*160)
            self.assertEqual(len(audio.turns),1)
            self.assertEqual(len(audio.turns[0]),FRAME*32*2)  # includes bounded pre-roll
        finally:bot.close()
    def test_streaming_idle_timer_uses_bounded_clarification(self):
        audio=FakeAudio();bot=BotFrame(audio)
        try:
            bot(ZERO)
            for _ in range(125):bot(ZERO)
            bot.pending.result(timeout=2)
            self.assertEqual(audio.turns,[b""])
            self.assertEqual(bot(ZERO),b"\x02\x00"*160)
        finally:bot.close()
    def test_end_flush_and_close_signal(self):
        audio=FakeAudio(end=True);bot=BotFrame(audio)
        try:
            bot(ZERO)
            for _ in range(10):bot(SAMPLE)
            for _ in range(20):bot(ZERO)
            bot.pending.result(timeout=2)
            self.assertEqual(bot(ZERO),b"\x02\x00"*160)
            self.assertTrue(bot.closing_ready);self.assertEqual(bot(ZERO),ZERO)
        finally:bot.close()
    def test_quiet_onset_is_preserved_in_preroll(self):
        audio=FakeAudio();bot=BotFrame(audio)
        quiet=struct.pack("<160h",*([180]*160))
        try:
            bot(ZERO)
            for _ in range(3):bot(quiet)
            for _ in range(10):bot(SAMPLE)
            for _ in range(20):bot(ZERO)
            bot.pending.result(timeout=2)
            bot(ZERO)
            self.assertEqual(len(audio.turns),1)
            self.assertTrue(audio.turns[0].startswith(upsample(ZERO+quiet*3)[:-2]))
        finally:bot.close()
    def test_three_quick_turns_while_asr_pending_are_not_a_hangup(self):
        gate=threading.Event()
        second=struct.pack("<160h",*([1100]*160));third=struct.pack("<160h",*([1200]*160))
        class SlowAudio(FakeAudio):
            def turn(self,pcm):
                if not self.turns:
                    self.turns.append(pcm)
                    if not gate.wait(2):raise RuntimeError("test worker timeout")
                    return Decision("test","hello"),b"\x02\x00"*160
                return super().turn(pcm)
        audio=SlowAudio();bot=BotFrame(audio)
        try:
            bot(ZERO)
            for sample in (SAMPLE,second,third):
                for _ in range(10):bot(sample)
                for _ in range(20):bot(ZERO)
            self.assertFalse(bot.closed)
            self.assertIsNotNone(bot.deferred)
            self.assertLessEqual(len(bot.deferred),MAX_UTTERANCE)
            self.assertEqual(bot.deferred,second*10+ZERO*20+DEFERRED_GAP+third*10+ZERO*20)
            gate.set();bot.pending.result(timeout=2);bot(ZERO)
            bot.pending.result(timeout=2);bot(ZERO)
            self.assertEqual(len(audio.turns),2)
            self.assertIn(upsample(second),audio.turns[1])
            self.assertIn(upsample(third),audio.turns[1])
            self.assertFalse(bot.closing_ready)
        finally:gate.set();bot.close()
    def test_true_deferred_overflow_still_fails_closed(self):
        gate=threading.Event()
        class SlowAudio(FakeAudio):
            def turn(self,pcm):
                gate.wait(3)
                return super().turn(pcm)
        audio=SlowAudio();bot=BotFrame(audio)
        try:
            for _ in range(10):bot(SAMPLE)
            for _ in range(20):bot(ZERO)
            for _ in range(MAX_UTTERANCE//FRAME):bot(SAMPLE)
            self.assertIsNotNone(bot.deferred)
            for _ in range(10):bot(SAMPLE)
            for _ in range(20):bot(ZERO)
            self.assertTrue(bot.closing_ready)
            self.assertIsNone(bot.deferred)
        finally:gate.set();bot.close()
    def test_resampling_runs_in_worker_not_realtime_callback(self):
        release=threading.Event();started=threading.Event();thread_ids=[]
        audio=FakeAudio();bot=BotFrame(audio)
        caller_thread=threading.get_ident()
        def delayed_resample(pcm):
            thread_ids.append(threading.get_ident());started.set()
            if not release.wait(2):raise RuntimeError("fixture timeout")
            return upsample(pcm)
        try:
            with patch("rose_media_bridge.upsample",side_effect=delayed_resample):
                bot(ZERO)
                for _ in range(10):bot(SAMPLE)
                for _ in range(20):bot(ZERO)
                self.assertTrue(started.wait(1))
                self.assertNotEqual(thread_ids,[caller_thread])
                self.assertFalse(bot.pending.done())
                self.assertEqual(len(bot(ZERO)),FRAME)
                self.assertFalse(bot.closed)
                release.set()
                bot.pending.result(timeout=2)
                self.assertEqual(bot(ZERO),b"\x02\x00"*160)
                self.assertEqual(audio.turns,[upsample(ZERO+SAMPLE*10+ZERO*20)])
        finally:release.set();bot.close()
    def test_deadline_expires_even_if_asr_never_returns_and_no_new_frames(self):
        time_now=[100.0]
        gate=threading.Event();started=threading.Event()
        class Slow(FakeAudio):
            def turn(self,pcm):
                started.set();gate.wait(3)
                return super().turn(pcm)
        audio=Slow();bot=BotFrame(audio,inference_timeout=1.0,clock=lambda:time_now[0])
        try:
            bot(ZERO)
            for _ in range(10):bot(SAMPLE)
            for _ in range(20):bot(ZERO)
            self.assertTrue(started.wait(1))
            original=bot.pending
            # A caller may speak a possible stop while the first inference hangs.
            for _ in range(10):bot(SAMPLE)
            for _ in range(20):bot(ZERO)
            self.assertIsNotNone(bot.deferred)
            time_now[0]=100.999;self.assertFalse(bot.closing_ready)
            time_now[0]=101.0
            self.assertTrue(bot.closing_ready)
            self.assertEqual(bot.close_reason,"inference_timeout")
            self.assertIsNone(bot.deferred);self.assertFalse(bot.incoming);self.assertFalse(bot.out)
            self.assertIsNone(bot.pending);self.assertIsNone(bot.pending_deadline)
            self.assertFalse(audio.brain.ended)  # no fabricated opt-out
            gate.set();original.result(timeout=2)
            self.assertEqual(bot(SAMPLE),ZERO)
            self.assertEqual(bot(ZERO),ZERO)
            self.assertEqual(len(audio.turns),1)  # deferred utterance never submitted after closure
        finally:gate.set();bot.close()
    def test_result_completed_late_is_not_played(self):
        now=[50.0];bot=BotFrame(FakeAudio(),inference_timeout=1.0,clock=lambda:now[0])
        try:
            bot(ZERO)
            for _ in range(10):bot(SAMPLE)
            for _ in range(20):bot(ZERO)
            bot.pending.result(timeout=2)
            now[0]=51.0
            self.assertEqual(bot(ZERO),ZERO)
            self.assertTrue(bot.closing_ready)
            self.assertEqual(bot.close_reason,"inference_timeout")
        finally:bot.close()
    def test_each_deferred_inference_gets_fresh_bounded_deadline(self):
        now=[10.0];gate=threading.Event();second_started=threading.Event();second_gate=threading.Event()
        class Slow(FakeAudio):
            def turn(self,pcm):
                if not self.turns:
                    gate.wait(3)
                else:
                    second_started.set();second_gate.wait(3)
                return super().turn(pcm)
        bot=BotFrame(Slow(),inference_timeout=1.0,clock=lambda:now[0])
        try:
            bot(ZERO)
            for _ in range(2):
                for _ in range(10):bot(SAMPLE)
                for _ in range(20):bot(ZERO)
            self.assertIsNotNone(bot.deferred)
            now[0]=10.8;gate.set();bot.pending.result(timeout=2);bot(ZERO)
            self.assertTrue(second_started.wait(1));self.assertAlmostEqual(bot.pending_deadline,11.8)
            now[0]=11.1;self.assertFalse(bot.closing_ready)
            now[0]=11.8;self.assertTrue(bot.closing_ready)
            self.assertEqual(bot.close_reason,"inference_timeout")
        finally:gate.set();second_gate.set();bot.close()
    def test_worker_exception_clears_buffers_and_closes(self):
        class Broken(FakeAudio):
            def turn(self,pcm):raise RuntimeError("synthetic inference error")
        bot=BotFrame(Broken())
        try:
            bot(ZERO)
            for _ in range(10):bot(SAMPLE)
            for _ in range(20):bot(ZERO)
            with self.assertRaises(RuntimeError):bot.pending.result(timeout=2)
            self.assertEqual(bot(ZERO),ZERO)
            self.assertTrue(bot.closing_ready)
            self.assertEqual(bot.close_reason,"inference_error")
            self.assertIsNone(bot.pending);self.assertFalse(bot.out)
        finally:bot.close()
    def test_inference_timeout_is_bounded_and_finite(self):
        for bad in (0,True,float("nan"),float("inf"),-1,13):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                BotFrame(FakeAudio(),inference_timeout=bad)
    def test_optimized_upsampling_is_identical_to_reference(self):
        import random
        rng=random.Random(20261225)
        for samples in ([],[32767],[-32768],[-32768,32767,0,-1,1], [rng.randrange(-32768,32768) for _ in range(8000)]):
            data=struct.pack("<"+"h"*len(samples),*samples)
            old=[]
            for i,x in enumerate(samples):
                old.extend((x,(x+samples[min(i+1,len(samples)-1)])//2))
            self.assertEqual(upsample(data),struct.pack("<"+"h"*len(old),*old))
        with self.assertRaises(struct.error):upsample(b"\x01")
if __name__=="__main__":unittest.main()
