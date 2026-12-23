"""Actual Local-only early barge-in + G711/noise regression; no real caller/SIP/recording."""
import os,tempfile,threading,time,subprocess as S,random,math,array
from pathlib import Path
from spoken_local_lab import SpokenLab
from synthetic_spoken_socket_pump import receive_notice,send_pcm,ZERO
from record_only_spoken_lab import clean_synthetic_turn
from faq_no_record_one_shot import personal_intro_pcm,repeat_intro_pcm,build_bank,StrictIntro,introduction,base
from rose_advanced import VoskInput
def telephone_pcm(p,codec):
    encoding="pcm_mulaw" if codec=="mulaw" else "pcm_alaw"
    raw=S.run(["ffmpeg","-v","error","-i",str(p),"-ac","1","-ar","8000","-c:a",encoding,"-f",codec,"pipe:1"],capture_output=True,check=True).stdout
    data=S.run(["ffmpeg","-v","error","-f",codec,"-ar","8000","-ac","1","-i","pipe:0","-ar","8000","-f","s16le","pipe:1"],input=raw,capture_output=True,check=True).stdout
    x=array.array("h");x.frombytes(data);rng=random.Random(77);rms=math.sqrt(sum(v*v for v in x)/max(1,len(x)));amp=max(100,rms*.06)
    x=array.array("h",(max(-32768,min(32767,int(v+rng.uniform(-amp,amp)))) for v in x))
    return clean_synthetic_turn(x.tobytes())
def main():
    os.umask(0o077);assets=base/"faq-no-record-synthetic-assets-20261223";fixtures=Path(os.environ["GL_BARGE_FIXTURES"])
    asr=VoskInput(base/"asr-20261223/vosk-model-small-fa-0.42");primary=personal_intro_pcm();repeat=repeat_intro_pcm();bank=build_bank()
    SpokenLab.CASES=("early_identity","early_yes_only","early_then_fresh_yes")
    with tempfile.TemporaryDirectory(prefix="gl-early-turn-") as td:
        lab=SpokenLab(Path(td))
        try:
            lab.launch()
            for case,early,answer,reprompt,allowed,codec in (
                ("early_identity",fixtures/"caller_repeat_identity.wav",fixtures/"caller_yes_available.wav",primary,True,"mulaw"),
                ("early_yes_only",fixtures/"caller_yes_available.wav",assets/"caller_no.wav",repeat,False,"alaw"),
                ("early_then_fresh_yes",fixtures/"caller_yes_available.wav",fixtures/"caller_yes_available.wav",None,True,"mulaw")):
                pump,peer,uid=lab.pair(case);errors=[]
                def speak_early():
                    try:
                        time.sleep(1.20);send_pcm(peer,telephone_pcm(early,codec)+ZERO*25)
                    except Exception:errors.append("early_fixture")
                def caller():
                    try:
                        q=threading.Thread(target=speak_early,daemon=True);q.start()
                        receive_notice(peer,primary);q.join(3)
                        if reprompt is not None:receive_notice(peer,reprompt)
                        time.sleep(.35)
                        send_pcm(peer,telephone_pcm(answer,codec)+ZERO*30)
                        if not allowed:receive_notice(peer,bank.pcm("decline"))
                    except Exception:errors.append("synthetic_peer")
                t=threading.Thread(target=caller,daemon=True);t.start()
                brain=StrictIntro(bank,lambda _: "unknown",training_review=True,prior_interest_verified=False,question_collection_consent=False,typed_actions=False)
                try:
                    decision=introduction(pump,brain,asr,primary,repeat);t.join(3)
                    expected_repeat=1 if reprompt is not None else 0
                    print("EARLY_CASE="+case+";repeats="+str(brain.repeats)+";permission="+str(brain.permission)+";result="+decision.intent+";errors="+str(len(errors)),flush=True)
                    assert not errors and not t.is_alive() and brain.repeats==expected_repeat and brain.permission is allowed
                    assert decision.clip==("intro" if allowed else "decline")
                finally:pump.close();peer.close()
        finally:lab.close()
    print("EARLY_BARGE_IN_G711_NOISE_AND_FRESH_CONFIRMATION_ACTUAL_LOCAL_PASS_NO_SIP",flush=True)
if __name__=="__main__":main()
