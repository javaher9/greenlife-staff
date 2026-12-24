"""One consent-first staff-only rehearsal; no recording, real booking or patient write."""
import base64,contextlib,gzip,hashlib,io,json,os,re,signal,subprocess as S,sys,time,wave
from pathlib import Path
import faq_no_record_one_shot as pilot
from intro_policy import StrictIntro as OriginalStrictIntro,conversation_category
from natural_intro import natural_introduction
from rose_advanced import Decision,gate,norm

CLIPS={}
KEYDIR=pilot.base/"one-shot-faq-staff-callback-key-20261224"
def authorize():
    key=KEYDIR/"private.pem"
    if not key.is_file() or key.is_symlink() or key.stat().st_mode&0o077:
        raise RuntimeError("key unavailable or consumed")
    cipher=base64.b64decode(os.environ["STAFF_AUTH"],validate=True)
    used=key.with_name("consuming.pem")
    if used.exists():raise RuntimeError("key consumption in progress")
    os.replace(key,used)
    try:
        dec=S.run(["openssl","pkeyutl","-decrypt","-inkey",str(used),"-pkeyopt","rsa_padding_mode:oaep","-pkeyopt","rsa_oaep_md:sha256","-pkeyopt","rsa_mgf1_md:sha256"],input=cipher,capture_output=True,timeout=5)
    finally:used.unlink(missing_ok=True)
    if dec.returncode:raise RuntimeError("invalid authorization")
    obj=json.loads(dec.stdout)
    if (set(obj)!={"p","e","h","k"} or not re.fullmatch(r"\+989\d{9}",obj["p"])
        or type(obj["e"]) is not int or not 0<obj["e"]-time.time()<=300
        or not re.fullmatch(r"[a-f0-9]{64}",obj["h"])
        or not re.fullmatch(r"[a-f0-9]{32}",obj["k"])):
        raise RuntimeError("authorization invalid or expired")
    enc=Path(os.environ["STAFF_CLIPS"])
    if hashlib.sha256(enc.read_bytes()).hexdigest()!=obj["h"]:raise RuntimeError("asset mismatch")
    dec=S.run(["openssl","enc","-d","-aes-256-cbc","-pbkdf2","-in",str(enc),"-pass","stdin"],input=(obj["k"]+"\n").encode(),capture_output=True,timeout=10)
    if dec.returncode:raise RuntimeError("asset unlock failure")
    with gzip.GzipFile(fileobj=io.BytesIO(dec.stdout)) as f:
        raw=f.read(1500000)
    bank=json.loads(raw)
    if set(bank)!={"greeting","test_offer","test_confirm"}:raise RuntimeError("asset keys")
    for name,data in bank.items():
        wav=base64.b64decode(data,validate=True)
        with wave.open(io.BytesIO(wav),"rb") as f:
            if (f.getnchannels(),f.getsampwidth(),f.getframerate(),f.getcomptype())!=(1,2,8000,"NONE") or not 8000<=f.getnframes()<=8000*20:
                raise RuntimeError("asset format")
            CLIPS[name]=f.readframes(f.getnframes())
    return obj
class Overlay:
    def __init__(self,base):self.base=base
    def available(self,k):return k in CLIPS or self.base.available(k)
    def pcm(self,k):return CLIPS[k] if k in CLIPS else self.base.pcm(k)
class StaffTest(OriginalStrictIntro):
    def __init__(self,*args,**kw):
        super().__init__(*args,**kw);self.test_pending=False;self.test_confirmed=False
    def respond(self,text,confidence=1.0):
        prior=self.permission
        if not prior:
            d=super().respond(text,confidence)
            if self.permission and d.intent=="permission":
                self.test_pending=True
                return Decision("permission","test_offer")
            return d
        t=norm(text);label=gate(t);cat=conversation_category(text,confidence)
        if self.test_pending and cat=="explicit_negative":
            self.test_pending=False;self.ended=True
            return self._reply("test_declined","decline")
        if self.test_pending and cat=="agreement" and confidence>=.90:
            self.turns+=1;self.test_pending=False;self.test_confirmed=True
            print("PILOT_MOCK_SLOT_CONFIRMED_NO_REAL_BOOKING",flush=True)
            return Decision("mock_slot_confirmed","test_confirm")
        if self.test_pending and confidence>=.55 and cat=="unclear":
            self.test_pending=False
        if label=="appointment" and confidence>=.90 and not self.ended:
            self.turns+=1
            if self.turns>20:
                self.ended=True;return self._reply("limit","decline")
            self.test_pending=True
            return Decision("mock_slot_offer","test_offer")
        if self.test_pending and cat in {"confidence_low","no_speech"}:
            self.clarifies+=1
            if self.clarifies>=3:
                self.ended=True;return self._reply("silence_limit","decline")
            return Decision("mock_slot_repeat","test_offer")
        return super().respond(text,confidence)

def self_test():
    class Dummy:
        def available(self,k):return True
    b=StaffTest(Dummy(),lambda x:"unknown",training_review=True)
    assert b.respond("بله",.99).clip=="test_offer"
    assert b.respond("بله",.4).clip=="test_offer"
    assert not b.test_confirmed
    assert b.respond("بله",.99).clip=="test_confirm" and b.test_confirmed
    b=StaffTest(Dummy(),lambda x:"unknown",training_review=True)
    assert b.respond("نه",.99).ended and not b.permission
    b=StaffTest(Dummy(),lambda x:"unknown",training_review=True)
    b.respond("بله",.99)
    assert b.respond("نه",.99).ended and not b.test_confirmed
    print("STAFF_MOCK_FLOW_TESTS_PASS",flush=True)
def main():
    with contextlib.redirect_stdout(io.StringIO()):self_test()
    print("STAFF_MOCK_FLOW_TESTS_PASS",flush=True)
    orig_bank=pilot.build_bank
    pilot.authorization=authorize
    pilot.personal_intro_pcm=lambda:CLIPS["greeting"]
    pilot.build_bank=lambda:Overlay(orig_bank())
    pilot.StrictIntro=StaffTest
    # Keep the previously verified, short generic invitation; never replay the custom greeting for ordinary ambiguity.
    pilot.introduction=natural_introduction
    # The normal main retains line/route isolation, expiry checks and restoration.
    if hasattr(pilot,"interrupted"):signal.signal(signal.SIGTERM,pilot.interrupted)
    try:pilot.main()
    except BaseException:
        print("PILOT_ABORTED_FAIL_CLOSED",flush=True);sys.exit(1)
if __name__=="__main__":main()
