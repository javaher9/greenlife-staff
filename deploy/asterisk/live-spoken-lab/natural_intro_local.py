"""Actual isolated Local Asterisk/Vosk synthetic tests, no SIP, no recipient, no record."""
import hashlib,json,os,tempfile,threading,time
from pathlib import Path
from early_barge_in_local import telephone_pcm
from spoken_local_lab import SpokenLab
from synthetic_spoken_socket_pump import receive_notice,send_pcm,ZERO
from faq_no_record_one_shot import repeat_intro_pcm,build_bank,StrictIntro,base
from rose_advanced import VoskInput
from natural_intro import natural_introduction

def main():
    os.umask(0o077)
    assets=base/"faq-no-record-synthetic-assets-20261223"
    manifest=json.loads((assets/"manifest.json").read_text())
    for name in ("caller_yes.wav","caller_no.wav","caller_ambiguous.wav"):
        p=assets/name
        assert p.is_file() and not p.is_symlink() and hashlib.sha256(p.read_bytes()).hexdigest()==manifest[name]
    bank=build_bank();primary=bank.pcm("greetings");repeat=repeat_intro_pcm();clarify=bank.pcm("clarify")
    prompts={"primary":primary,"short":repeat,"clarify":clarify}
    assert len({hashlib.sha256(p).hexdigest() for p in prompts.values()})==3
    asr=VoskInput(base/"asr-20261223/vosk-model-small-fa-0.42")
    # Explicit expected audio sequences: no accidental repeat of the full greeting.
    cases=(
       ("ambig_yes",("primary","short"),("caller_ambiguous.wav","caller_yes.wav"),True),
       ("ambig_twice_yes",("primary","short","clarify"),("caller_ambiguous.wav","caller_ambiguous.wav","caller_yes.wav"),True),
       ("ambig_no",("primary","short"),("caller_ambiguous.wav","caller_no.wav"),False),
       ("quiet_twice",("primary","clarify"),(None,None),False),
       ("no_immediate",("primary",),("caller_no.wav",),False))
    SpokenLab.CASES=tuple(c[0] for c in cases)
    with tempfile.TemporaryDirectory(prefix="gl-natural-intro-only-") as td:
        lab=SpokenLab(Path(td))
        try:
            lab.launch()
            for case,sequence,answers,allowed in cases:
                pump,peer,_=lab.pair(case);errors=[]
                def caller():
                    try:
                        for i,(clip,name) in enumerate(zip(sequence,answers)):
                            receive_notice(peer,prompts[clip]);time.sleep(.35)
                            if name:send_pcm(peer,telephone_pcm(assets/name,"mulaw" if i%2==0 else "alaw")+ZERO*30)
                            else:time.sleep(5.5) # receive_notice allows 3s idle; actual capture window is 7s
                        if not allowed:receive_notice(peer,bank.pcm("decline"))
                    except Exception as exc:errors.append(type(exc).__name__);print("SYNTHETIC_PEER_ERROR",case,type(exc).__name__,str(exc),flush=True)
                t=threading.Thread(target=caller,daemon=True);t.start()
                brain=StrictIntro(bank,lambda _:"unknown",training_review=True,typed_actions=False)
                try:
                    d=natural_introduction(pump,brain,asr,primary,repeat);t.join(4)
                    print("NATURAL_LOCAL_CASE",case,"permission",brain.permission,"repeats",brain.repeats,"errors",len(errors),flush=True)
                    assert not t.is_alive() and not errors and brain.permission is allowed and brain.repeats==len(sequence)-1
                    assert d.clip==("intro" if allowed else "decline")
                finally:pump.close();peer.close()
        finally:lab.close()
    print("NATURAL_INTRO_LOCAL_PASS_NO_SIP_NO_RECORD",flush=True)
if __name__=="__main__":main()
