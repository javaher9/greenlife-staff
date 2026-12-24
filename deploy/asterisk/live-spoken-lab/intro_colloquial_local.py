"""Local-only regression through the real AudioSocket + Vosk using existing synthetic fixtures.
No recording, SIP, dialling external extensions, or production config changes.
"""
import hashlib,json,os,tempfile,threading,time
from pathlib import Path
from early_barge_in_local import telephone_pcm
from spoken_local_lab import SpokenLab
from synthetic_spoken_socket_pump import receive_notice,send_pcm,ZERO
from faq_no_record_one_shot import personal_intro_pcm,repeat_intro_pcm,build_bank,StrictIntro,introduction,base
from rose_advanced import VoskInput
from intro_policy import MAX_INTRO_TURNS

def main():
    os.umask(0o077)
    assets=base/"faq-no-record-synthetic-assets-20261223"
    manifest=json.loads((assets/"manifest.json").read_text())
    for name in ("caller_ambiguous.wav","caller_yes.wav","caller_no.wav"):
        p=assets/name
        assert p.is_file() and not p.is_symlink() and hashlib.sha256(p.read_bytes()).hexdigest()==manifest[name]
    primary=personal_intro_pcm();repeat=repeat_intro_pcm();bank=build_bank()
    asr=VoskInput(base/"asr-20261223/vosk-model-small-fa-0.42")
    # Synthetic fixtures only: report confidence/category/recognized phrase to calibrate
    # the ordinary permission gate, never log speech from real calls.
    from rose_media_bridge import upsample
    from intro_policy import conversation_category
    for name in ("caller_yes.wav","caller_areh.wav","caller_no.wav","caller_ambiguous.wav"):
        p=assets/name
        if not p.is_file() or p.is_symlink() or hashlib.sha256(p.read_bytes()).hexdigest()!=manifest.get(name):continue
        for codec in ("mulaw","alaw"):
            phrase,conf=asr.transcribe(upsample(telephone_pcm(p,codec)))
            print("SYNTHETIC_ASR_FIXTURE",name,codec,"category",conversation_category(phrase,conf),"confidence",round(conf,3),"text",repr(phrase),flush=True)
    class SyntheticOnlyASR:
        def transcribe(self,pcm):
            phrase,confidence=asr.transcribe(pcm)
            print("LOCAL_SYNTHETIC_CAPTURE", "samples",len(pcm)//2,
                  "confidence",round(confidence,3),"text",repr(phrase),flush=True)
            return phrase,confidence
    traced_asr=SyntheticOnlyASR()
    SpokenLab.CASES=("repeat_twice_yes","repeat_then_no")
    with tempfile.TemporaryDirectory(prefix="gl-intro-colloquial-local-") as td:
        lab=SpokenLab(Path(td))
        try:
            lab.launch()
            for case,answers,allowed in (
                ("repeat_twice_yes",("caller_ambiguous.wav","caller_ambiguous.wav","caller_yes.wav"),True),
                ("repeat_then_no",("caller_ambiguous.wav","caller_no.wav"),False)):
                pump,peer,_=lab.pair(case);errors=[]
                def caller():
                    try:
                        for i,name in enumerate(answers):
                            receive_notice(peer,primary if i==0 else repeat)
                            time.sleep(.35)
                            send_pcm(peer,telephone_pcm(assets/name,"mulaw" if i%2==0 else "alaw")+ZERO*30)
                        if not allowed:receive_notice(peer,bank.pcm("decline"))
                    except Exception:errors.append("fixture_peer")
                t=threading.Thread(target=caller,daemon=True);t.start()
                brain=StrictIntro(bank,lambda _: "unknown",training_review=True)
                try:
                    decision=introduction(pump,brain,traced_asr,primary,repeat);t.join(4)
                    print(f"LOCAL_INTRO_CASE={case};repeat_count={brain.repeats};permission={brain.permission};decision={decision.intent};errors={len(errors)}",flush=True)
                    assert not errors and not t.is_alive()
                    assert brain.permission is allowed and brain.repeats==len(answers)-1
                    assert decision.clip==("intro" if allowed else "decline")
                finally:pump.close();peer.close()
        finally:lab.close()
    print("COLLOQUIAL_INTRO_ISOLATED_LOCAL_PASS_NO_SIP_NO_RECORD",flush=True)
if __name__=="__main__":main()
