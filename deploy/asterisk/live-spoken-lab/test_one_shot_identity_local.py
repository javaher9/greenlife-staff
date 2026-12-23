"""Actual Local Asterisk reprompt rehearsal, two synthetic cases only; no SIP or real caller."""
import os,tempfile,threading,time
from pathlib import Path
from spoken_local_lab import SpokenLab,pcm8
from synthetic_spoken_socket_pump import receive_notice,send_pcm,ZERO
from record_only_spoken_lab import clean_synthetic_turn
from faq_no_record_one_shot import personal_intro_pcm,repeat_intro_pcm,build_bank,StrictIntro,introduction,base
from rose_advanced import VoskInput
def main():
    os.umask(0o077)
    assets=base/"faq-no-record-synthetic-assets-20261223"
    asr=VoskInput(base/"asr-20261223/vosk-model-small-fa-0.42")
    primary=personal_intro_pcm();repeat=repeat_intro_pcm();bank=build_bank()
    for text,conf,expected in (("نه",1,"intro_declined"),("بله ولی نه",1,"intro_declined"),("بله",.89,"repeat_permission"),("",0,"repeat_permission"),("سلام",1,"repeat_permission"),("دوباره بگو تو کی هستی",1,"repeat_identity"),("شما کی هستین",1,"repeat_identity"),("صدات نیومد",1,"repeat_identity")):
        b=StrictIntro(bank,lambda _: "unknown",training_review=True)
        d=b.respond(text,conf)
        assert d.intent==expected and not b.permission
        if expected in {"repeat_permission","repeat_identity"}:
            assert b.respond("نمیدونم شاید",1).intent=="intro_declined" and b.ended and b.repeats==1
    print("STRICT_POLICY_NEGATIVE_UNCLEAR_AND_LOW_CONFIDENCE_DENY_VERIFIED",flush=True)
    SpokenLab.CASES=("identity_yes","identity_no")
    with tempfile.TemporaryDirectory(prefix="gl-faq-reprompt-") as td:
        lab=SpokenLab(Path(td))
        try:
            lab.launch()
            for case,second,allowed in (("identity_yes","caller_yes",True),("identity_no","caller_no",False)):
                pump,peer,uid=lab.pair(case);errors=[]
                def caller():
                    try:
                        receive_notice(peer,primary);time.sleep(.30)
                        send_pcm(peer,clean_synthetic_turn(pcm8(base/"one-shot-identity-fixture-20261223.wav"))+ZERO*25)
                        receive_notice(peer,primary);time.sleep(.30)
                        send_pcm(peer,clean_synthetic_turn(pcm8(assets/(second+".wav")))+ZERO*25)
                        if not allowed:receive_notice(peer,bank.pcm("decline"))
                    except Exception:errors.append("synthetic_peer_failed")
                t=threading.Thread(target=caller,daemon=True);t.start()
                brain=StrictIntro(bank,lambda _: "unknown",training_review=True,prior_interest_verified=False,question_collection_consent=False,typed_actions=False)
                try:
                    decision=introduction(pump,brain,asr,primary,repeat);t.join(3)
                    print("REPROMPT_CASE="+case+";repeat="+str(brain.repeats)+";permission="+str(brain.permission)+";intent="+decision.intent,flush=True)
                    assert not errors and not t.is_alive() and brain.repeats==1 and brain.permission is allowed
                    assert decision.clip==("intro" if allowed else "decline")
                finally:pump.close();peer.close()
        finally:lab.close()
    print("ACTUAL_LOCAL_IDENTITY_REPEAT_YES_AND_NO_VERIFIED_NO_EXTERNAL_CALL",flush=True)
if __name__=="__main__":main()
