"""Synthetic only: identity replay, explicit contextual yes and one trained FAQ through Local Asterisk."""
import os,tempfile,threading,time,socket
from pathlib import Path
from spoken_local_lab import SpokenLab,pcm8
from synthetic_spoken_socket_pump import receive_notice,send_pcm,ZERO
from record_only_spoken_lab import clean_synthetic_turn
from faq_no_record_one_shot import personal_intro_pcm,repeat_intro_pcm,build_bank,StrictIntro,introduction,base
from rose_advanced import VoskInput,AudioRehearsal
from rose_media_bridge import BotFrame,_frames
from live_audiosocket_adapter import read_packet
from spoken_lab_support import actual_fragment
def main():
    os.umask(0o077)
    assets=base/"faq-no-record-synthetic-assets-20261223"
    identity=Path(os.environ["GL_CONTEXT_FIXTURES"])/"caller_repeat_identity.wav"
    yes=Path(os.environ["GL_CONTEXT_FIXTURES"])/"caller_yes_available.wav"
    asr=VoskInput(base/"asr-20261223/vosk-model-small-fa-0.42")
    primary=personal_intro_pcm();repeat=repeat_intro_pcm();bank=build_bank()
    for text in ("بله فرصت دارم","آره وقت دارم","بله بفرمایید","بفرمایید","در خدمتم"):
        brain=StrictIntro(bank,lambda _: "unknown",training_review=True)
        assert brain.respond("شما کی هستین",1).intent=="repeat_identity"
        assert brain.respond(text,.99).clip=="intro" and brain.permission
    for text in ("نه","بله فرصت ندارم","بله ولی نه","آره نمی تونم","شاید"):
        brain=StrictIntro(bank,lambda _: "unknown",training_review=True);brain.respond("شما کی هستین",1)
        assert brain.respond(text,1).clip=="decline" and not brain.permission
    SpokenLab.CASES=("contextual_yes",)
    with tempfile.TemporaryDirectory(prefix="gl-contextual-yes-") as td:
        lab=SpokenLab(Path(td))
        try:
            lab.launch();pump,peer,uid=lab.pair("contextual_yes");errors=[]
            def caller():
                try:
                    receive_notice(peer,primary);time.sleep(.30)
                    send_pcm(peer,clean_synthetic_turn(pcm8(identity))+ZERO*25)
                    receive_notice(peer,primary);time.sleep(.30)
                    send_pcm(peer,clean_synthetic_turn(pcm8(yes))+ZERO*25)
                except Exception:errors.append(True)
            t=threading.Thread(target=caller,daemon=True);t.start()
            brain=StrictIntro(bank,lambda _: "unknown",training_review=True,prior_interest_verified=False,question_collection_consent=False,typed_actions=False)
            try:
                decision=introduction(pump,brain,asr,primary,repeat);t.join(3)
                assert not errors and not t.is_alive() and brain.repeats==1 and brain.permission and decision.clip=="intro"
                print("CONTEXTUAL_IDENTITY_REPLAY_AND_YES_PERMISSION_PASS",flush=True)
                decisions=[]
                class Obs(AudioRehearsal):
                    def turn(self,pcm):
                        d,reply=super().turn(pcm);decisions.append(d.clip);return d,reply
                bot=BotFrame(Obs(brain,asr));bot.out=_frames(bank.pcm("intro"))
                stop=threading.Event();matched=threading.Event()
                def tx():
                    try:
                        sample=ZERO*(len(bank.pcm("intro"))//320+30)+clean_synthetic_turn(pcm8(assets/"caller_cost_advanced.wav"))+ZERO*750
                        start=time.monotonic()
                        from live_audiosocket_adapter import packet
                        for off in range(0,len(sample),320):
                            if stop.is_set():break
                            goal=start+off/16000
                            if time.monotonic()<goal:time.sleep(goal-time.monotonic())
                            peer.sendall(packet(16,sample[off:off+320]))
                    except OSError:pass
                def rx():
                    buf=bytearray()
                    try:
                        while not stop.is_set():
                            try:kind,data=read_packet(peer)
                            except socket.timeout:continue
                            if kind!=16:break
                            buf.extend(data)
                            if actual_fragment(bytes(buf),bank.pcm("price_initial")):matched.set();break
                            if len(buf)>500000:break
                    except (EOFError,OSError):pass
                    finally:buf.clear()
                a=threading.Thread(target=tx,daemon=True);b=threading.Thread(target=rx,daemon=True);a.start();b.start()
                deadline=time.monotonic()+30
                try:
                    while time.monotonic()<deadline and not matched.is_set():
                        _,frame=pump.next(.5);pump.send(bot(frame))
                    assert matched.is_set() and "price_initial" in decisions
                    print("CONTEXTUAL_YES_ACTUAL_LOCAL_TRAINED_PRICE_REPLY_PASS",flush=True)
                finally:
                    stop.set();bot.close();pump.close();peer.close();a.join(1);b.join(1)
            finally:pump.close();peer.close()
        finally:lab.close()
    print("CONTEXTUAL_IDENTITY_YES_AND_FAQ_LOCAL_E2E_NO_RECORD_NO_SIP",flush=True)
if __name__=="__main__":main()
