"""Persistent, local, test-only AudioSocket receiver for GreenLife.

Never originates a call, writes a dialplan, records, sends SMS, sets appointments
or hangs up a generic PBX channel. A live controller must explicitly originate
one independently authorized call with the returned one-time UUID. The receiver
only accepts loopback packets bearing that exact UUID, before a strict expiry.
"""
from __future__ import annotations
import collections
import contextlib
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import socket
import socketserver
import stat
import statistics
import struct
import subprocess
import threading
import time
import uuid
import wave
from permit import claim_once, validate, check_approved_lines
from runtime import ROLES, normalized, has, STOP, NO, RECORD_REFUSAL

FRAME=320
ZERO=bytes(FRAME)
MAX_WAV=320000+4096
MAX_PROMPT=15
MAX_TURN=7
MAX_SESSION=100
MAX_TURNS=13

VOICE_LABELS={"rose":"female","davoodi":"male",
              "yasaman":"female","camellia":"female"}
COMMON_SCRIPTS={
  "repeat_permission":"این فقط یک تماس آزمایشی از گرین‌لایف است و ضبط نمی‌شود. اجازه می‌دهید ادامه بدهم؟",
  "decline":"متوجه شدم. تماس را پایان می‌دهم. روز خوبی داشته باشید.",
  "clarify":"ببخشید، پاسخ را واضح متوجه نشدم. لطفاً دوباره بفرمایید.",
  "finish":"ممنون از وقتی که گذاشتید. این تماس آزمایشی بود. خداحافظ.",
  "medical_referral":"برای پاسخ به این موضوع باید با همکار درمانی صحبت کنید. در این تماس آزمایشی توصیه پزشکی نمی‌دهم.",
  "record_refusal":"حتماً. هیچ مکالمه‌ای ضبط نمی‌شود.",
}
SLOT_SCRIPTS={
  "test_offer":"برای تمرین، دو زمان فرضی شنبه ساعت ده یا دوازده را پیشنهاد می‌کنم؛ هیچ نوبت واقعی ثبت نمی‌شود. کدام زمان را انتخاب می‌کنید؟",
  "confirm_10":"شنبه ساعت ده، فقط به عنوان نوبت فرضی در این تمرین. همین زمان مورد تأیید شماست؟",
  "confirm_12":"شنبه ساعت دوازده، فقط به عنوان نوبت فرضی در این تمرین. همین زمان مورد تأیید شماست؟",
  "mock_confirmed":"نوبت تمرینی مورد تأیید قرار گرفت. هیچ نوبت واقعی یا پیامی ثبت نشد. ممنون از همکاری شما.",
}
VISIT_SCRIPTS={
  "after_visit":"برای تمرین پیگیری بعد از مراجعه تماس گرفته‌ام؛ در این تماس فقط آزمایشی، از تجربه فرضی مراجعه راضی بودید؟",
  "happy_end":"از بازخورد شما ممنونم. این فقط یک تمرین بود و هیچ اطلاعاتی ثبت نشد.",
}
def scripts(role):
    if role not in ROLES: raise ValueError("role_unknown")
    return {
      "test_greeting":f"سلام، من {ROLES[role][0]}، دستیار صوتی گرین‌لایف هستم. این تماس آزمایشی است و ضبط نمی‌شود. فرصت دارید؟",
      **COMMON_SCRIPTS,
      **(VISIT_SCRIPTS if role=="camellia" else SLOT_SCRIPTS),
    }

def _private_regular(path, *, directory=False):
    path=Path(path)
    st=path.lstat()
    if (path.is_symlink() or st.st_uid!=os.getuid() or st.st_mode & 0o077
            or not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode))):
        raise ValueError("private_path_invalid")
    return path

def _bounded_private_bytes(path,limit):
    path=_private_regular(path)
    if path.stat().st_size>limit: raise ValueError("file_too_large")
    with path.open("rb") as f: data=f.read(limit+1)
    if len(data)>limit: raise ValueError("file_too_large")
    return data

def required_manifest(role):
    return {"schema":1,"role":role,"voice":VOICE_LABELS[role],"owner_reviewed":False,
            "prompts":{k:{"sha256":"", "transcript":text} for k,text in scripts(role).items()}}

class ApprovedBank:
    """Do not infer prompt identity/gender from a filename or WAV format.

    The owner/reviewer confirms these exact transcripts and selected voice
    against the audio; a private manifest pins the reviewed audio bytes.
    """
    def __init__(self,root,role):
        folder=_private_regular(Path(root)/role,directory=True)
        m=json.loads(_bounded_private_bytes(folder/"manifest.json",32768))
        expected=scripts(role)
        if (set(m)!={"schema","role","voice","owner_reviewed","prompts"}
                or m["schema"]!=1 or m["role"]!=role or m["voice"]!=VOICE_LABELS[role]
                or m["owner_reviewed"] is not True or not isinstance(m["prompts"],dict)
                or set(m["prompts"])!=set(expected)):
            raise ValueError("prompt_manifest_unreviewed")
        self.clips={}
        for key,text in expected.items():
            p=m["prompts"][key]
            if (not isinstance(p,dict) or set(p)!={"sha256","transcript"}
                    or p["transcript"]!=text or not isinstance(p["sha256"],str)
                    or not re.fullmatch(r"[a-f0-9]{64}",p["sha256"])):
                raise ValueError("prompt_manifest_mismatch")
            data=_bounded_private_bytes(folder/(key+".wav"),MAX_WAV)
            if hashlib.sha256(data).hexdigest()!=p["sha256"]:raise ValueError("prompt_hash_mismatch")
            with wave.open(io.BytesIO(data),"rb") as f:
                if (f.getnchannels(),f.getsampwidth(),f.getframerate(),f.getcomptype())!=(1,2,8000,"NONE"):
                    raise ValueError("prompt_format")
                count=f.getnframes()
                pcm=f.readframes(count)
            if not 0<count<=8000*MAX_PROMPT or len(pcm)!=2*count or not any(pcm):
                raise ValueError("prompt_duration")
            self.clips[key]=pcm
    def pcm(self,key): return self.clips[key]

def packet(kind,data=b""):
    if not isinstance(data,bytes) or not 0<=kind<=255 or len(data)>65535:raise ValueError("bad_packet")
    return struct.pack("!BH",kind,len(data))+data

def read_exact(sock,n,deadline=None):
    b=bytearray()
    while len(b)<n:
        if deadline is not None:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise TimeoutError("media_handshake_expired")
            sock.settimeout(min(.3,remaining))
        part=sock.recv(n-len(b))
        if not part:raise EOFError
        b.extend(part)
    if deadline is not None and time.monotonic()>=deadline:raise TimeoutError("media_handshake_expired")
    return bytes(b)

def voiced(frame):
    return len(frame)==FRAME and sum(abs(v) for v in struct.unpack("<160h",frame))/160>=275

def upsample(pcm):
    a=struct.unpack("<"+"h"*(len(pcm)//2),pcm)
    b=[]
    for i,v in enumerate(a): b.extend((v,(v+a[min(i+1,len(a)-1)])//2))
    return struct.pack("<"+"h"*len(b),*b)

class Pump:
    """Based on the earlier verified 20ms pump: bounded queue, UUID and frame validation."""
    def __init__(self,sock,expected,permit_expires=None):
        self.sock=sock
        # A TCP accept is not authorization: the entire exact UUID must arrive
        # within the permit window and a bounded handshake, before any audio.
        now=time.monotonic()
        deadline=now+1.0
        if permit_expires is not None:
            deadline=min(deadline,now+max(0.,permit_expires-time.time()))
        head=read_exact(sock,3,deadline)
        kind,size=struct.unpack("!BH",head)
        if kind!=1 or size!=16 or read_exact(sock,size,deadline)!=expected:
            raise ValueError("call_uuid_mismatch")
        if permit_expires is not None and time.time()>=permit_expires:
            raise TimeoutError("media_handshake_expired")
        self.sock.settimeout(.3)
        self.buffer=b""
        self.queue=collections.deque()
        self.cv=threading.Condition()
        self.stop=False;self.closed=False;self.failed=False
        self.discard=True
        self.thread=threading.Thread(target=self.loop,daemon=True)
        self.thread.start()
    def loop(self):
        try:
            while not self.stop:
                try: part=self.sock.recv(4096)
                except socket.timeout: continue
                if not part:break
                self.buffer+=part
                while len(self.buffer)>=3:
                    kind,size=struct.unpack("!BH",self.buffer[:3])
                    if not((kind==0 and size==0) or (kind==16 and 0<size<=3840 and size%FRAME==0)):
                        raise ValueError("bad_audio_frame")
                    if len(self.buffer)<3+size:break
                    data=self.buffer[3:3+size];self.buffer=self.buffer[3+size:]
                    with self.cv:
                        if kind==0:self.closed=True;self.queue.clear();self.cv.notify_all();return
                        for off in range(0,len(data),FRAME):
                            if not self.discard:
                                if len(self.queue)>=150:raise ValueError("media_overrun")
                                self.queue.append((time.monotonic(),data[off:off+FRAME]))
                        self.cv.notify_all()
        except Exception:
            with self.cv:self.failed=True;self.cv.notify_all()
        finally:
            with self.cv:self.closed=True;self.queue.clear();self.cv.notify_all()
    def reset(self,discard=False):
        with self.cv:
            self.queue.clear();self.discard=discard
            return time.monotonic()
    def next(self,timeout=.25):
        end=time.monotonic()+timeout
        with self.cv:
            while not self.queue:
                if self.closed or self.failed:raise EOFError
                left=end-time.monotonic()
                if left<=0:raise socket.timeout
                self.cv.wait(left)
            if self.closed or self.failed or self.stop:raise EOFError
            return self.queue.popleft()
    def ensure_active(self):
        with self.cv:
            if self.closed or self.failed or self.stop:raise EOFError
    def send(self,frame):
        if type(frame) is not bytes or len(frame)!=FRAME:raise ValueError("bad_out_frame")
        self.ensure_active()
        self.sock.sendall(packet(16,frame))
    def close(self):
        self.stop=True
        with contextlib.suppress(OSError):self.sock.shutdown(socket.SHUT_RDWR)
        self.sock.close();self.thread.join(.5)
        with self.cv:self.queue.clear();self.buffer=b""

def play_prompt(pump,pcm,deadline):
    """Play paced PCM and preserve bounded early speech only to detect a refusal."""
    pump.reset()
    early=bytearray();heard=False
    pcm=pcm.ljust((len(pcm)+FRAME-1)//FRAME*FRAME,b"\0")
    start=time.monotonic()
    def drain():
        nonlocal heard
        for _ in range(8):
            try:_,frame=pump.next(.001)
            except socket.timeout:break
            if voiced(frame): heard=True
            if len(early)<192000: early.extend(frame)
    for off in range(0,len(pcm),FRAME):
        target=start+off/16000
        if target>=deadline:raise TimeoutError("session_limit")
        if time.monotonic()<target:time.sleep(target-time.monotonic())
        drain();pump.send(pcm[off:off+FRAME])
    target=start+len(pcm)/16000
    if target>=deadline:raise TimeoutError("session_limit")
    if time.monotonic()<target:time.sleep(target-time.monotonic())
    drain()
    return pump.reset(), bytes(early) if heard else b""

def collect_fresh(pump,started,deadline):
    """Bounded fresh/partial evidence, with a verified prior 180ms quiet boundary.

    Incomplete PCM is retained in memory only for safety checks; its
    state is never "fresh" and cannot establish permission or confirmation.
    """
    data=bytearray();tail=bytearray();pre=bytearray();had=False
    quiet=0;complete=False;boundary=False;prequiet=0;uncertain=False
    last_stamp=started
    limit=min(started+MAX_TURN,deadline)
    while time.monotonic()<limit:
        try:stamp,frame=pump.next(min(.25,max(.001,limit-time.monotonic())))
        except socket.timeout:
            # Missing media is not silence. Never infer a completed phrase
            # from an exhausted packet stream.
            if had:break
            prequiet=0;boundary=False;pre.clear()
            continue
        if stamp<started:continue
        if stamp-last_stamp>.15 or stamp<last_stamp:
            if had:uncertain=True;quiet=0
            else:prequiet=0;boundary=False;pre.clear()
        last_stamp=stamp
        loud=voiced(frame)
        if not had and not boundary:
            if loud:
                prequiet=0;pre.clear()
                if len(tail)<48000:tail.extend(frame)
                continue
            prequiet+=1
            if tail and len(tail)<48000:tail.extend(frame)
            pre.extend(frame)
            if len(pre)>FRAME*12:del pre[:-FRAME*12]
            if prequiet>=9:boundary=True
            continue
        if loud:
            if not had:data.extend(pre);pre.clear()
            had=True;quiet=0
        elif had:quiet+=1
        else:
            pre.extend(frame)
            if len(pre)>FRAME*12:del pre[:-FRAME*12]
        if had:data.extend(frame)
        if quiet>=20:complete=True;break
        if len(data)>=FRAME*300:break
    return (bytes(data) if had else b"",
            "fresh" if had and complete and not uncertain else "incomplete" if had else "overlap" if tail else "silence",
            bytes(tail))

class LocalASR:
    """Vosk in memory only; strict types/ranges and conservative word confidence."""
    def __init__(self,model):
        from vosk import Model, SetLogLevel
        SetLogLevel(-1); self.model=Model(str(model))
    def transcribe(self,pcm):
        if not pcm or len(pcm)%2 or len(pcm)>192000:return "",0.
        from vosk import KaldiRecognizer
        rec=KaldiRecognizer(self.model,16000);rec.SetWords(True)
        data=upsample(pcm);parts=[]
        for n in range(0,len(data),6400):
            if rec.AcceptWaveform(data[n:n+6400]):parts.append(json.loads(rec.Result()))
        parts.append(json.loads(rec.FinalResult()))
        texts=[];confidence=[]
        for part in parts:
            if not isinstance(part,dict) or not isinstance(part.get("text",""),str):
                return "",0.
            text=part.get("text","").strip();words=part.get("result",[])
            texts.append(text)
            if not isinstance(words,list):return " ".join(texts),0.
            fields=[]
            for word in words:
                if (not isinstance(word,dict) or not isinstance(word.get("word"),str)
                        or type(word.get("conf")) not in (float,int)
                        or not math.isfinite(word["conf"]) or not 0<=word["conf"]<=1):
                    return " ".join(texts),0.
                fields.append(word["word"]);confidence.append(word["conf"])
            if normalized(" ".join(fields))!=normalized(text):return " ".join(texts),0.
        # Each word must pass; averaging could hide one low-confidence keyword.
        return " ".join(texts).strip(),min(confidence) if confidence else 0.

NEG_TOKEN=set(map(normalized,("نه","خیر","نخیر","نمیخوام","ندارم","نداریم","شاید")))
AGREE=set(map(normalized,("بله","آره","بلی","باشه","حتما","بفرمایید","بفرمایین","بفرما","بله بفرمایید","بله بفرمایین","آره بفرمایید","آره بفرمایین","بله بفرما","بله فرصت دارم","فرصت دارم","وقت دارم","بله لطفا","گوش میدم","گوش می دم","اجازه میدم","اجازه می دم","گوش می کنم")))
S10=set(map(normalized,("ده","10","۱۰","ساعت ده","ساعت 10","ساعت ۱۰","شنبه ساعت ده")))
S12=set(map(normalized,("دوازده","12","۱۲","ساعت دوازده","ساعت 12","ساعت ۱۲","شنبه ساعت دوازده")))
def refusal(text):
    s=normalized(text)
    return has(s,STOP+NO+("خداحافظ","بس کنید","تمایل ندارم","نمیخوام ادامه","نمی خوام ادامه","دیگه زنگ نزن")) or bool(set(s.split())&NEG_TOKEN)
def confidence_ok(c):
    return type(c) in (int,float) and math.isfinite(c) and .90<=c<=1.

class TestPolicy:
    """Small bounded real-media dialogue. No writes, real appointments or recording."""
    def __init__(self,role):
        if role not in ROLES:raise ValueError("role_unknown")
        self.role=role;self.state="permission";self.misses=0;self.ended=False;self.confirmed=False
        self.resume=None;self.permission=False
    def stop(self,key="decline"):
        self.ended=True;return key
    def next(self,text,confidence,fresh=True):
        if self.ended:return "finish"
        s=normalized(text)
        # Explicit stop outranks all other intents, including low-confidence refusal.
        if refusal(text):
            if self.permission and has(s,RECORD_REFUSAL) and not has(s,STOP+("خداحافظ","بس کنید")):
                return self.stop("record_refusal")
            return self.stop()
        if has(s,RECORD_REFUSAL):
            return self.stop("record_refusal")
        if has(s,("درد","دارو","عوارض","آمپول","درمان","تجویز","پزشک")):
            return self.stop("medical_referral")
        # Owner-only demonstration: accept a clear multiword permission phrase at
        # a lower but bounded threshold. Never lower slot/appointment confirmation
        # thresholds; refusals above still win and ambiguous/no evidence clarifies.
        owner_test_permission = (self.state=="permission" and s in AGREE and len(s.split())>=2
                                 and type(confidence) in (float,int) and math.isfinite(confidence)
                                 and .75<=confidence<=1.)
        if not fresh or not (confidence_ok(confidence) or owner_test_permission):return self.unclear()
        if self.state=="permission" and s in AGREE:
            self.permission=True;self.misses=0
            if self.role=="camellia":self.state="visit";return "after_visit"
            self.state="choice";return "test_offer"
        if self.state=="choice":
            if s in S10 or s in S12:
                self.state="confirm";self.misses=0;return "confirm_10" if s in S10 else "confirm_12"
        if self.state=="confirm" and s in AGREE:
            self.confirmed=True;return self.stop("mock_confirmed")
        if self.state=="visit" and (s in AGREE or s in {"راضی","راضی بودم","خوب بود","عالی بود","خوبه"}):
            return self.stop("happy_end")
        return self.unclear()
    def unclear(self):
        self.misses+=1
        if self.misses>=3:return self.stop()
        return "repeat_permission" if self.state=="permission" else "clarify"

def run_session(sock,call_id,bank,asr,role,permit_expires=None):
    """Talk to authenticated AudioSocket; return a fixed result label only."""
    policy=TestPolicy(role);pump=None
    deadline=time.monotonic()+MAX_SESSION
    try:
        pump=Pump(sock,call_id.bytes,permit_expires=permit_expires)
        key="test_greeting"
        for _ in range(MAX_TURNS):
            started,early=play_prompt(pump,bank.pcm(key),deadline)
            if policy.ended:break
            early_text,_=asr.transcribe(early)
            pump.ensure_active()
            if refusal(early_text) or has(normalized(early_text),RECORD_REFUSAL):
                key=policy.next(early_text,0.,False);continue
            fresh,state,tail=collect_fresh(pump,started,deadline)
            tail_text,_=asr.transcribe(tail)
            pump.ensure_active()
            if refusal(tail_text) or has(normalized(tail_text),RECORD_REFUSAL):
                key=policy.next(tail_text,0.,False);continue
            text,conf=asr.transcribe(fresh)
            pump.ensure_active()
            # Early or incomplete positive speech never counts as consent;
            # only complete fresh audio can authorize the next step.
            key=policy.next(text,conf,state=="fresh")
        return "mock_confirmed" if policy.confirmed else "ended_no_booking"
    except (EOFError,OSError,ValueError,TimeoutError,RuntimeError):
        return "media_closed"
    finally:
        if pump:pump.close()
        else:sock.close()

class ArmedReceiver:
    """Single persistent in-process arm; listener is ephemeral and never dials.

    The external owner must separately originate only the exact reviewed call.
    This receiver intentionally never invokes Asterisk, so it cannot route or
    hang up unrelated desk channels, including during expiry/cleanup.
    """
    def __init__(self,bank_root,asr_model,state_dir,secret,allowed_phone,armed_media_enabled=False,probe=None,approved_role_lines=None):
        self.bank_root=Path(bank_root);self.asr_model=Path(asr_model)
        self.state_dir=_private_regular(state_dir,directory=True)
        self.secret=secret;self.allowed_phone=allowed_phone
        self.approved_role_lines=check_approved_lines({} if approved_role_lines is None else approved_role_lines)
        self.enabled=armed_media_enabled is True;self.probe=probe
        self.lock=threading.Lock();self.result="idle";self.active=None
        self.asr=None
    def status(self):
        results={}
        for role in ROLES:
            try:ApprovedBank(self.bank_root,role);ready=True
            except (OSError,ValueError,TypeError,wave.Error,EOFError,KeyError):ready=False
            results[role]={"reviewed_prompt_bank":ready,"expected_voice":VOICE_LABELS[role]}
        with self.lock:
            return {"mode":"manual_test_receiver","roles":results,
                    "asr_model_present":self.asr_model.is_dir(),
                    "asr_loaded":self.asr is not None,
                    "armed_media_enabled":self.enabled,"active":self.active is not None,"last_result":self.result,
                    "real_calls_verified":False,"automatic_dialing":False,"recording":False}
    def arm(self,p,sig):
        if not self.enabled:raise ValueError("arming_disabled")
        p=validate(p,sig,self.secret,self.allowed_phone,approved_role_lines=self.approved_role_lines)
        with self.lock:
            if self.active is not None:raise ValueError("receiver_busy")
            if self.probe is None or self.probe.check() is not True:raise ValueError("pbx_not_idle")
            # Load reviewed clips and working ASR before claiming the expiring permit.
            bank=ApprovedBank(self.bank_root,p["role"])
            if self.asr is None:self.asr=LocalASR(self.asr_model)
            if self.probe.check() is not True:raise ValueError("pbx_not_idle")
            claim_once(self.state_dir/"used.db",p,sig,self.secret,self.allowed_phone,approved_role_lines=self.approved_role_lines)
            listener=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
            try:
                listener.bind(("127.0.0.1",0));listener.listen(1);listener.settimeout(.3)
                cid=uuid.uuid4();expires=p["expires"]
                self.active=cid;self.result="armed"
                port=listener.getsockname()[1]
                th=threading.Thread(target=self._accept,args=(listener,cid,expires,bank,p["role"]),daemon=True)
                th.start()
            except BaseException:
                listener.close();self.active=None;self.result="arm_failed";raise
            return {"uuid":str(cid),"port":port,"host":"127.0.0.1","expires":expires,
                    "dialed":False,"recording":False,"idle_snapshot_only":True}
    def _accept(self,listener,cid,expires,bank,role):
        result="expired_no_media"
        try:
            while time.time()<expires:
                try:sock,addr=listener.accept()
                except socket.timeout:continue
                if addr[0]!="127.0.0.1" or time.time()>=expires:
                    sock.close();continue
                listener.close()
                result=run_session(sock,cid,bank,self.asr,role,permit_expires=expires)
                break
        except Exception:result="receiver_failed"
        finally:
            listener.close()
            with self.lock:self.active=None;self.result=result

class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        if not hasattr(socket,"SO_PEERCRED"):return
        _,uid,_=struct.unpack("3i",self.connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        if uid!=os.getuid():return
        self.connection.settimeout(3)
        try:
            raw=self.rfile.readline(8193)
            req=json.loads(raw) if len(raw)<=8192 else {}
            if req=={"action":"health"}:out=self.server.receiver.status()
            elif isinstance(req,dict) and set(req)=={"action","permit","signature"} and req["action"]=="arm_test":
                out=self.server.receiver.arm(req["permit"],req["signature"])
            else:out={"error":"unsupported_action"}
        except Exception:out={"error":"request_denied"}
        self.wfile.write(json.dumps(out,ensure_ascii=False).encode()+b"\n")

def serve(path,receiver):
    path=Path(path)
    _private_regular(path.parent,directory=True)
    if path.exists() or path.is_symlink():
        if path.is_symlink() or not stat.S_ISSOCK(path.lstat().st_mode):raise ValueError("socket_path_invalid")
        with socket.socket(socket.AF_UNIX) as probe:
            try:probe.connect(str(path))
            except ConnectionRefusedError:path.unlink()
            else:raise RuntimeError("receiver_already_running")
    with socketserver.UnixStreamServer(str(path),Handler) as server:
        server.receiver=receiver
        os.chmod(path,0o600)
        try:server.serve_forever(poll_interval=.5)
        finally:path.unlink(missing_ok=True)

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description="GreenLife local manual test media receiver")
    parser.add_argument("--bank-root",required=True)
    parser.add_argument("--asr-model",required=True)
    parser.add_argument("--state-dir",required=True)
    parser.add_argument("--socket",required=True)
    parser.add_argument("--arm-enabled",action="store_true")
    args=parser.parse_args()
    os.umask(0o077)
    state=_private_regular(args.state_dir,directory=True)
    cfg=json.loads(_bounded_private_bytes(state/"settings.json",8192))
    if set(cfg)!={"secret_hex","allowed_phone","approved_role_lines"}:raise ValueError("configuration")
    secret=bytes.fromhex(cfg["secret_hex"])
    if len(secret)<32 or not isinstance(cfg["allowed_phone"],str) or not re.fullmatch(r"09[0-9]{9}",cfg["allowed_phone"]):raise ValueError("configuration")
    from probe import AsteriskProbe
    serve(args.socket,ArmedReceiver(args.bank_root,args.asr_model,state,secret,cfg["allowed_phone"],args.arm_enabled,AsteriskProbe(),cfg["approved_role_lines"]))
