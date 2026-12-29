"""Private local voice runtime: persistent readiness + synthetic dialogue only.

No dialing, audio capture, real booking, or patient data. A real adapter must be
independently reviewed and tested; readiness of assets is not transport readiness.
"""
import argparse
import json
import os
import pathlib
import re
import socket
import socketserver
import stat
import struct
import unicodedata
import wave
from dataclasses import dataclass

ROLES = {
    "rose": ("رز", "first_contact", "rose-20261223"),
    "davoodi": ("داوودی", "first_contact", "davoodi-20261223"),
    "yasaman": ("نیلوفر", "scheduled_followup", "niloufar"),
    "camellia": ("کاملیا", "after_visit", "camellia"),
}
ASSET_KEYS = {"greetings", "hello", "intro", "offer", "decline", "clarify", "callback"}
MAX_INPUT = 8192

def normalized(s):
    if not isinstance(s, str): return ""
    s = unicodedata.normalize("NFKC", s).translate(str.maketrans({"ي":"ی","ك":"ک","آ":"ا","‌":" "}))
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip().lower()

def has(s, phrases):
    return any(normalized(p) in s for p in phrases)

STOP = ("تماس نگیر", "زنگ نزن", "مزاحم نش", "شماره منو حذف", "از فهرست تماس حذف", "تماس رو قطع کن", "تماس را قطع کن", "مکالمه رو قطع کن", "مکالمه را قطع کن")
NO = ("نمی خوام", "نمیخوام", "علاقه ندارم", "وقت ندارم", "نه ممنون", "نه مرسی")
RECORD_REFUSAL = ("ضبط نکن", "ضبط رو قطع", "ضبط نشه", "نمی خوام ضبط", "رضایت ندارم")
YES = set(map(normalized, ("بله","آره","باشه","بفرمایید","بله بفرمایید","بله فرصت دارم","بله لطفا","حتما")))
@dataclass
class Conversation:
    role: str
    state: str = "permission"
    missed: int = 0
    recording_opt_in: bool = False
    fake_slot: str = ""
    def start(self):
        if self.role not in ROLES: raise ValueError("unknown role")
        return f"سلام، من {ROLES[self.role][0]}، دستیار صوتی گرین‌لایف هستم. این تماس آزمایشی است. فرصت دارید؟"
    def reply(self, text):
        if self.state == "ended": return {"reply":"", "state":self.state}
        s=normalized(text)
        def done(reply):
            return {"reply":reply,"state":self.state,"test_slot":self.fake_slot,
                    "real_booking":False,"recording_active":False}
        if has(s,STOP):
            self.state="ended"; self.recording_opt_in=False
            return done("متوجه شدم؛ تماس را پایان می‌دهم.")
        if has(s,RECORD_REFUSAL):
            self.recording_opt_in=False
            if self.state=="recording_consent": self.state="discussion"
            return done("حتماً، هیچ صدایی ضبط نمی‌شود. ادامه بدهیم؟")
        if has(s,NO) or "نه" in s.split():
            if self.state=="recording_consent":
                self.state="discussion"; self.recording_opt_in=False
                return done("حتماً، بدون ضبط ادامه می‌دهیم.")
            self.state="ended"; self.recording_opt_in=False
            return done("متشکرم. روز خوبی داشته باشید.")
        if self.state=="permission" and s in YES:
            self.state="recording_consent"; self.missed=0
            return done("برای ارزیابی همین تست با ضبط مکالمه موافقید؟ در این نسخه آزمایشی ضبط واقعی فعال نیست.")
        if self.state=="recording_consent" and s in YES:
            self.recording_opt_in=True; self.state="discussion"; self.missed=0
            return done("ممنون. این صرفاً آزمایش است و ضبط واقعی انجام نمی‌شود. چه کمکی از من برمی‌آید؟")
        if self.state=="discussion":
            if has(s,("نوبت","ویزیت","مشاوره","وقت بگیر")) and self.role in ("rose","davoodi","yasaman"):
                self.state="slot_choice"; self.missed=0
                return done("برای تمرین، شنبه ساعت 10 یا 12 را پیشنهاد می‌دهم. کدام را انتخاب می‌کنید؟ هیچ نوبت واقعی ثبت نمی‌شود.")
            if has(s,("ناراضی","درد","عارضه","مشکل","پزشک")):
                self.state="ended"
                return done("این موضوع را باید همکار انسانی بررسی کند. برای وضعیت فوری با مرکز درمانی تماس بگیرید.")
            if self.role=="camellia" and has(s,("راضی","خوب بود","خوبه","عالی")):
                self.state="ended"
                return done("از بازخورد شما ممنونم. این صرفاً یک تمرین بود.")
            if has(s,("قیمت","هزینه","درمان","چند کیلو")):
                return done("برای پاسخ دقیق نیاز به ارزیابی همکار درمانی است. مایلید یک نوبت تمرینی تنظیم کنیم؟")
        if self.state=="slot_choice":
            if s in set(map(normalized,("10","۱۰","ده","ساعت ده","ساعت 10","ساعت ۱۰"))):
                self.fake_slot="TEST-SAT-10"
            elif s in set(map(normalized,("12","۱۲","دوازده","ساعت دوازده","ساعت 12","ساعت ۱۲"))):
                self.fake_slot="TEST-SAT-12"
            if self.fake_slot:
                self.state="slot_confirm"; self.missed=0
                return done("همین ساعت آزمایشی مورد تأیید شماست؟ نوبت واقعی نیست.")
        if self.state=="slot_confirm" and s in YES:
            self.state="ended"; self.recording_opt_in=False
            return done("نوبت تمرینی تأیید شد. هیچ نوبت واقعی یا پیامی ثبت نشد. ممنون.")
        self.missed+=1
        if self.missed>=2:
            self.state="ended"; self.recording_opt_in=False
            return done("متوجه نشدم. برای جلوگیری از اشتباه، تماس تمرینی را پایان می‌دهم.")
        return done("ببخشید، ممکن است واضح‌تر بفرمایید؟")

def valid_wave(path):
    try:
        with wave.open(str(path), "rb") as stream:
            return (stream.getnchannels()==1 and stream.getsampwidth()==2
                    and stream.getframerate() in (8000,16000,24000,48000)
                    and stream.getnframes()>0 and bool(stream.readframes(1)))
    except (OSError, EOFError, wave.Error):
        return False

def readiness(root):
    root=pathlib.Path(root)
    asr=(root/"asr-20261223"/"vosk-model-small-fa-0.42").is_dir()
    results={}
    for slug,(name,role,bank) in ROLES.items():
        missing=sorted(k for k in ASSET_KEYS if not valid_wave(root/bank/(k+".wav")))
        results[slug]={"name":name,"role":role,"bank_ready":not missing,"missing_assets":missing,
                       "asr_assets_present":asr,"transport_ready":False,"automatic_dialing":False,
                       "recording_ready":False,"simulation_ready":True}
    return {"mode":"synthetic_only","roles":results,"real_calls":False}

def handle(req,root):
    if not isinstance(req,dict): return {"error":"invalid_request"}
    if req.get("action")=="health" and set(req)=={"action"}: return readiness(root)
    if req.get("action")=="simulate" and set(req)=={"action","role","utterances"}:
        turns=req["utterances"]
        if req["role"] not in ROLES or not isinstance(turns,list) or len(turns)>12 or any(not isinstance(v,str) or len(v)>500 for v in turns):
            return {"error":"invalid_simulation"}
        c=Conversation(req["role"]); output=[{"reply":c.start(),"state":c.state}]
        for turn in turns:
            output.append(c.reply(turn))
            if c.state=="ended": break
        return {"mode":"synthetic_only","turns":output,"real_calls":False}
    return {"error":"unsupported_action"}

class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        # Only the Unix service owner can use this local-only socket.
        if hasattr(socket,"SO_PEERCRED"):
            _,uid,_=struct.unpack("3i",self.connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            if uid!=os.getuid(): return
        self.connection.settimeout(3)
        try:
            raw=self.rfile.readline(MAX_INPUT+1)
            if len(raw)>MAX_INPUT: raise ValueError("oversize")
            response=handle(json.loads(raw),self.server.bank_root)
        except (ValueError,TypeError,KeyError,OSError): response={"error":"invalid_request"}
        self.wfile.write((json.dumps(response,ensure_ascii=False)+"\n").encode())

def serve(path,root):
    path=pathlib.Path(path); parent=path.parent
    parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    st=parent.stat()
    if st.st_uid!=os.getuid() or st.st_mode & 0o077 or parent.is_symlink():
        raise RuntimeError("socket directory must be private to service user")
    if path.exists() or path.is_symlink():
        if path.is_symlink() or not stat.S_ISSOCK(path.lstat().st_mode): raise RuntimeError("unsafe socket path")
        with socket.socket(socket.AF_UNIX) as probe:
            try: probe.connect(str(path))
            except ConnectionRefusedError: path.unlink()
            else: raise RuntimeError("service already running")
    os.umask(0o077)
    with socketserver.UnixStreamServer(str(path),Handler) as server:
        server.bank_root=root
        os.chmod(path,0o600)
        try: server.serve_forever(poll_interval=.5)
        finally: path.unlink(missing_ok=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--bank-root",required=True)
    parser.add_argument("--socket")
    p=parser.parse_args()
    if p.socket: serve(p.socket,p.bank_root)
    else: print(json.dumps(readiness(p.bank_root),ensure_ascii=False))
