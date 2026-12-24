"""Current-pin Local Asterisk overlap regression using existing manifest-verified audio only."""
import hashlib,json,os,tempfile,threading,time
from pathlib import Path
from early_barge_in_local import telephone_pcm
from spoken_local_lab import SpokenLab
from synthetic_spoken_socket_pump import receive_notice,send_pcm,ZERO
from faq_no_record_one_shot import personal_intro_pcm,repeat_intro_pcm,build_bank,StrictIntro,introduction,base
from rose_advanced import VoskInput

def main():
    os.umask(0o077)
    assets=base/"faq-no-record-synthetic-assets-20261223"
    manifest=json.loads((assets/"manifest.json").read_text())
    for name in ("caller_yes.wav","caller_no.wav","caller_ambiguous.wav"):
        p=assets/name
        assert p.is_file() and not p.is_symlink() and hashlib.sha256(p.read_bytes()).hexdigest()==manifest[name]
    primary=personal_intro_pcm(); repeat=repeat_intro_pcm(); bank=build_bank()
    asr=VoskInput(base/"asr-20261223/vosk-model-small-fa-0.42")
    cases=(("early_yes_fresh_no","caller_no.wav",False,True,"alaw"),("early_yes_reprompt_yes","caller_yes.wav",True,True,"mulaw"),("early_yes_separate_yes","caller_yes.wav",True,False,"mulaw"))
    SpokenLab.CASES=tuple(x[0] for x in cases)
    with tempfile.TemporaryDirectory(prefix="gl-colloquial-barge-") as td:
        lab=SpokenLab(Path(td))
        try:
            lab.launch()
            for case,answer,allowed,reprompt,codec in cases:
                pump,peer,_=lab.pair(case); errors=[]
                def early():
                    try:
                        time.sleep(1.2)
                        send_pcm(peer,telephone_pcm(assets/"caller_yes.wav",codec)+ZERO*25)
                    except Exception: errors.append("early")
                def caller():
                    try:
                        t=threading.Thread(target=early,daemon=True);t.start()
                        receive_notice(peer,primary);t.join(3)
                        assert not t.is_alive()
                        if reprompt: receive_notice(peer,repeat)
                        time.sleep(.35)
                        send_pcm(peer,telephone_pcm(assets/answer,codec)+ZERO*30)
                        if not allowed: receive_notice(peer,bank.pcm("decline"))
                    except Exception: errors.append("peer")
                t=threading.Thread(target=caller,daemon=True);t.start()
                brain=StrictIntro(bank,lambda _: "unknown",training_review=True)
                try:
                    decision=introduction(pump,brain,asr,primary,repeat); t.join(4)
                    print("CURRENT_PIN_OVERLAP_CASE",case,"permission",brain.permission,"repeats",brain.repeats,"result",decision.intent,"errors",len(errors),flush=True)
                    assert not errors and not t.is_alive()
                    assert brain.permission is allowed and brain.repeats==int(reprompt)
                    assert decision.clip==("intro" if allowed else "decline")
                finally: pump.close();peer.close()
        finally: lab.close()
    print("CURRENT_PIN_OVERLAP_PASS_NO_SIP_NO_RECORD",flush=True)
if __name__=="__main__":main()
