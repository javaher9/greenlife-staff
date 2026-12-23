"""One-shot outbound test controller. Invoked explicitly by owner-authorized workflow only.
No recorder, manager, monitor, external model, transcript, messages or booking.
The encrypted envelope on stdin binds one number, expiry and FAQ archive. Never retry.
"""
import base64,fcntl,hashlib,json,os,re,signal,socket,subprocess as S,sys,time,uuid,wave
from pathlib import Path as P
from rose_advanced import BASE,DRAFT,SpeechBank,LocalIntent,VoskInput,AudioRehearsal,Rehearsal,norm,gate
from rose_media_bridge import BotFrame,upsample,_frames
from synthetic_spoken_socket_pump import Pump,play_complete,voiced
from test_local_asterisk_lab import free_port,wait_for

ARCHIVE_SHA="648521f1213cef8a84a39e3a4ce9cb9e67532a5788a38a1e7ccb3264d98258db"
MANIFEST_SHA="7db631b828089a8f30ca0761f2c7283da890ea4cdbf7c1e2ab77830dbd82f6cb"
os.umask(0o077)
home=P.home()
root=home/".local/greenlife-voip-native-20261222"
w=home/".local/greenlife-sip-service-20261222"
base=home/".local/share/greenlife-voice-pilot"

def authorization():
    key=base/"one-shot-faq-key-20261223/private.pem"
    if not key.is_file() or key.is_symlink() or key.stat().st_mode&0o077:
        raise RuntimeError("one-time authorization unavailable")
    cipher=base64.b64decode(sys.stdin.read(400).strip(),validate=True)
    if len(cipher)!=256:raise RuntimeError("one-time authorization invalid")
    consuming=key.with_name("consuming.pem")
    os.replace(key,consuming)
    try:
        dec=S.run(["openssl","pkeyutl","-decrypt","-inkey",str(consuming),"-pkeyopt","rsa_padding_mode:oaep","-pkeyopt","rsa_oaep_md:sha256","-pkeyopt","rsa_mgf1_md:sha256"],input=cipher,capture_output=True,timeout=5)
    finally:consuming.unlink(missing_ok=True)
    if dec.returncode:raise RuntimeError("invalid authorization")
    try:obj=json.loads(dec.stdout)
    except ValueError:raise RuntimeError("invalid authorization") from None
    if (set(obj)!={"p","e","d","m"} or not isinstance(obj["p"],str) or not re.fullmatch(r"\+989\d{9}",obj["p"])
        or type(obj["e"]) is not int or not 0<obj["e"]-time.time()<=300
        or obj["d"]!=ARCHIVE_SHA or obj["m"]!="faq-no-record-once"):
        raise RuntimeError("expired or invalid authorization")
    return obj

def personal_intro_pcm():
    path=base/"one-shot-faq-personal-intro-20261223.wav"
    if not path.is_file() or path.is_symlink() or path.stat().st_mode&0o077 or hashlib.sha256(path.read_bytes()).hexdigest()!="2c5d0a487ce20a80acea20e18854f03ab731629ddbc339b70682072e9abfb8a2":
        raise RuntimeError("approved personal test introduction unavailable")
    with wave.open(str(path),"rb") as f:
        if (f.getnchannels(),f.getsampwidth(),f.getframerate())!=(1,2,8000):raise RuntimeError("unexpected prompt format")
        return f.readframes(f.getnframes())

def repeat_intro_pcm():
    p=base/"one-shot-faq-repeat-permission-20261223.wav"
    if not p.is_file() or p.is_symlink() or p.stat().st_mode&0o077 or hashlib.sha256(p.read_bytes()).hexdigest()!="af8a06b2c421c9f4541f4eed8653a3d4f38b2b463c370a877c555d5216d58195":
        raise RuntimeError("verified repeat permission prompt unavailable")
    with wave.open(str(p),"rb") as f:
        if (f.getnchannels(),f.getsampwidth(),f.getframerate())!=(1,2,8000):raise RuntimeError("unexpected repeat prompt format")
        return f.readframes(f.getnframes())

def build_bank():
    assets=base/"faq-no-record-synthetic-assets-20261223"; mf=assets/"manifest.json"
    if not assets.is_dir() or assets.is_symlink() or assets.stat().st_mode&0o077 or mf.is_symlink():
        raise RuntimeError("private verified bank unavailable")
    raw=mf.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=MANIFEST_SHA:raise RuntimeError("bank manifest mismatch")
    manifest=json.loads(raw); required=BASE|DRAFT
    for k in required:
        path=assets/(k+".wav")
        if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=manifest[k+".wav"]:
            raise RuntimeError("voice file verification failed")
    return SpeechBank({k:assets/(k+".wav") for k in required},{k:manifest[k+".wav"] for k in required})

_CONV_NEG=re.compile(r"(?:^|\s)(?:نه|خیر|نخیر|نمیخوام|نمی خوام|نمی تونم|نمیتونم|نمی توانم|ندارم|نداریم)(?:\s|$)")
_CONV_IDENT=re.compile(r"دوباره|مجدد|تکرار|از اول|(?:کی|چه کسی)\s+هست(?:ی|ین|ید)|صدات(?:ون)?\s+(?:نیومد|نمیاد|نرسید)|نشنید")
_CONV_YES={"بله","آره","اره","بلی","آره اجازه میدم","بله اجازه میدم","بله بفرمایید","بفرمایید","در خدمتم","بله فرصت دارم","آره فرصت دارم","اره فرصت دارم","بلی فرصت دارم","بله وقت دارم","آره وقت دارم","اره وقت دارم","بلی وقت دارم","فرصت دارم","وقت دارم"}

def conversation_category(text,confidence):
    t=norm(text).strip(" .،؛؟!?:")
    if gate(t)=="optout" or _CONV_NEG.search(t):return "explicit_negative"
    if _CONV_IDENT.search(t):return "identity"
    if not t:return "no_speech"
    if t in _CONV_YES:return "agreement" if confidence>=.90 else "confidence_low"
    if confidence<.90:return "confidence_low"
    return "unclear"

class StrictIntro(Rehearsal):
    """Fresh complete ordinary conversational agreement only; unrelated to recording consent."""
    def __init__(self,*a,**kw):
        super().__init__(*a,**kw);self.permission=False;self.repeats=0
    def respond(self,text,confidence=1.0):
        if self.ended:return self._reply("ended",None)
        if not self.permission:
            cat=conversation_category(text,confidence)
            if cat=="explicit_negative":
                self.ended=True;return self._reply("intro_declined","decline")
            if cat=="agreement":
                self.permission=True
                return super().respond("بله",confidence)
            if self.repeats==0:
                self.repeats=1
                return self._reply("repeat_identity" if cat=="identity" else "repeat_permission",None)
            self.ended=True
            return self._reply("intro_declined","decline")
        return super().respond(text,confidence)

def play_prompt_capture(pump,pcm):
    """Intro-only bounded in-memory early audio; never a recording or consent receipt."""
    pump.begin();pump.end()
    early=bytearray();heard=False
    padded=pcm.ljust((len(pcm)+319)//320*320,b"\0")
    start=time.monotonic()
    def drain():
        nonlocal heard
        for _ in range(8):
            try:_,frame=pump.next(.001)
            except socket.timeout:break
            if voiced(frame):heard=True
            if len(early)<192000:early.extend(frame)
    for off in range(0,len(padded),320):
        goal=start+off/16000
        if time.monotonic()<goal:time.sleep(goal-time.monotonic())
        drain();pump.send(padded[off:off+320])
    goal=start+len(padded)/16000
    if time.monotonic()<goal:time.sleep(goal-time.monotonic())
    drain();completed,_=pump.end()
    return completed,bytes(early) if heard else b""

def collect_fresh_complete(pump,started,window=7):
    """Require a quiet boundary after complete prompt and a complete fresh caller utterance.
    Early tail cannot grant; silence packet suppression is handled by bounded inactivity.
    """
    data=bytearray();tail=bytearray();had=False;quiet=0;complete=False;last_voice=started;boundary=False
    limit=started+window
    while time.monotonic()<limit:
        try:stamp,frame=pump.next(min(.25,max(.01,limit-time.monotonic())))
        except socket.timeout:
            if had and time.monotonic()-last_voice>=.45 and not pump.failed and not pump.closed:
                complete=True;break
            continue
        if stamp<started:continue
        loud=voiced(frame)
        if not had and not boundary:
            if stamp-last_voice>=.18:
                boundary=True
            elif loud:
                last_voice=stamp
                if len(tail)<48000:tail.extend(frame)
                continue
            else:
                if tail and len(tail)<48000:tail.extend(frame)
                continue
        if loud:had=True;quiet=0;last_voice=stamp
        elif had:quiet+=1
        if had:data.extend(frame)
        if quiet>=20:complete=True;break
        if len(data)>=320*300:break
    return (bytes(data) if had and complete else b"",
            "fresh" if had and complete else "incomplete" if had else "overlap" if tail else "no_speech",
            bytes(tail))

def introduction(pump,brain,asr,primary,repeat):
    next_prompt=primary
    for i in range(2):
        started,early_pcm=play_prompt_capture(pump,next_prompt)
        et,ec=asr.transcribe(upsample(early_pcm)) if early_pcm else ("",0.0)
        first_early=conversation_category(et,ec)
        # A definite early refusal needs no further question at all.
        if first_early=="explicit_negative":
            decision=brain.respond(et,0.0)
            print("PILOT_INTRO_TURN="+str(i+1)+" early=explicit_negative fresh=not_requested result="+decision.intent,flush=True)
            early_pcm=b"";et=""
            play_complete(pump,brain.bank.pcm("decline"));return decision
        # When we heard an early question or answer, reduce dead air before confirmation.
        fresh_pcm,fresh_state,tail=collect_fresh_complete(pump,started,3 if first_early in {"identity","agreement"} else 7)
        tt,tc=asr.transcribe(upsample(tail)) if tail else ("",0.0)
        primary_cat=conversation_category(et,ec);tail_cat=conversation_category(tt,tc)
        rank={"explicit_negative":5,"identity":4,"agreement":3,"confidence_low":2,"unclear":1,"no_speech":0}
        if rank[tail_cat]>rank[primary_cat]:et,ec=tt,tc
        ft,fc=asr.transcribe(upsample(fresh_pcm)) if fresh_pcm else ("",0.0)
        early_cat=conversation_category(et,ec)
        fresh_cat=conversation_category(ft,fc) if fresh_state=="fresh" else fresh_state
        # Early agreement may only trigger a new prompt; a separate fresh agreement can grant.
        # Never ignore an explicit negative; early identity needs a full replay.
        if fresh_cat=="explicit_negative":
            decision=brain.respond(ft,fc)
        elif early_cat=="explicit_negative":
            decision=brain.respond(et,0.0)
        elif early_cat=="identity" and fresh_cat!="identity":
            decision=brain.respond(et,0.0)
        elif fresh_state=="fresh":
            decision=brain.respond(ft,fc)
        else:
            decision=brain.respond(et,0.0)
        # Never serialize speech, confidence number, phone or media. Bounded fixed labels only.
        print("PILOT_INTRO_TURN="+str(i+1)+" early="+early_cat+" fresh="+fresh_cat+" result="+decision.intent,flush=True)
        early_pcm=fresh_pcm=tail=b"";et=ft=tt=""
        if decision.intent in {"repeat_permission","repeat_identity"}:
            next_prompt=primary if decision.intent=="repeat_identity" else repeat
            continue
        if not brain.permission and decision.clip=="decline":
            play_complete(pump,brain.bank.pcm("decline"))
        return decision
    raise RuntimeError("intro gate state exhausted")

class LocalModel:
    def __init__(self):
        r=base/"brain-4b-20261223"; runtime=r/"runtime/llama-b13655"
        self.port=free_port()
        self.proc=S.Popen(["nice","-n","15",str(runtime/"llama-server"),"--host","127.0.0.1","--port",str(self.port),"-m",str(r/"Qwen3-4B-Q4_K_M.gguf"),"-c","2048","-t","6","-np","1","--jinja"],env=dict(os.environ,LD_LIBRARY_PATH=str(runtime)),cwd=r,stdin=S.DEVNULL,stdout=S.DEVNULL,stderr=S.DEVNULL,start_new_session=True)
        import urllib.request
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def ready():
            if self.proc.poll() is not None:raise RuntimeError("classifier startup failed")
            try:
                with opener.open(f"http://127.0.0.1:{self.port}/health",timeout=.5) as x:return x.status==200
            except OSError:return False
        try:wait_for(ready,45)
        except BaseException:self.close();raise
        self.intent=LocalIntent(self.port,timeout=5)
    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(5)
            except S.TimeoutExpired:self.proc.kill();self.proc.wait(3)

def stop_process(p):
    if p is not None and p.poll() is None:
        p.terminate()
        try:p.communicate(timeout=3)
        except S.TimeoutExpired:p.kill();p.communicate(timeout=3)

def main():
    obj=authorization();phone=obj["p"];expires=obj["e"]
    binary=root/"usr/sbin/asterisk";conf=w/"etc/asterisk.conf";ext=w/"etc/extensions.conf"
    if not binary.is_file() or not conf.is_file() or not ext.is_file() or ext.is_symlink() or not (w/"run/asterisk.ctl").is_socket():
        raise RuntimeError("pilot dependencies unavailable")
    arch=S.check_output(["dpkg-architecture","-qDEB_HOST_MULTIARCH"],text=True).strip()
    env={**os.environ,"LD_LIBRARY_PATH":f"{root}/usr/lib/{arch}:{root}/lib/{arch}:{root}/usr/lib","XDG_RUNTIME_DIR":f"/run/user/{os.getuid()}"}
    def cli(command,timeout=5):
        return S.run([str(binary),"-C",str(conf),"-rx",command],env=env,stdout=S.PIPE,stderr=S.PIPE,text=True,timeout=timeout)
    def channels():
        r=cli("core show channels concise")
        if r.returncode:raise RuntimeError("channel inventory unavailable")
        return [line.split("!")[0] for line in r.stdout.splitlines() if line.startswith("PJSIP/endpoint-2149-")]
    def verify_available():
        if S.run(["systemctl","--user","is-active","--quiet","greenlife-sip.service"],env=env).returncode:
            raise RuntimeError("isolated SIP unavailable")
        s=cli("pjsip show registrations")
        if s.returncode or not any("reg-2149/" in line and re.search(r"\bRegistered\b",line) for line in s.stdout.splitlines()):raise RuntimeError("line not registered")
        if "Syntax" not in cli("core show application AudioSocket").stdout:raise RuntimeError("AudioSocket unavailable")
        if channels():raise RuntimeError("dedicated line busy")
        if time.time()>expires:raise RuntimeError("authorization expired")
    lock=w/"single-message.lock"
    if lock.is_symlink():raise RuntimeError("unexpected lock")
    with lock.open("a") as guard:
        fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
        verify_available()
        original=ext.read_bytes();mode=ext.stat().st_mode&0o777
        if set(re.findall(rb"^\s*\[([^\]]+)\]",original,re.M))!={b"general",b"greenlife-sip-no-inbound"}:
            raise RuntimeError("unexpected dialplan")
        personal_intro=personal_intro_pcm();repeat_intro=repeat_intro_pcm();bank=build_bank();asr=VoskInput(base/"asr-20261223/vosk-model-small-fa-0.42")
        model=None;pending=None;listen=None;pump=None;bot=None;active=False;attempt=False
        call_id=uuid.uuid4()
        def replace(data):
            tmp=ext.with_name("extensions.one-shot.tmp")
            if tmp.exists() or tmp.is_symlink():raise RuntimeError("unsafe temp route")
            with tmp.open("xb") as f:f.write(data);f.flush();os.fsync(f.fileno())
            tmp.chmod(mode);os.replace(tmp,ext)
        try:
            model=LocalModel()
            listen=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
            listen.bind(("127.0.0.1",0));listen.listen(1);listen.settimeout(.75)
            port=listen.getsockname()[1]
            ctx="greenlife-voice-outbound-pilot"
            route=(original.rstrip()+f"\n\n[{ctx}]\nexten => s,1,Set(TIMEOUT(absolute)=125)\n same => n,AudioSocket({call_id},127.0.0.1:{port})\n same => n,Hangup()\n".encode())
            verify_available()
            replace(route);active=True
            reload=cli("dialplan reload");check=cli("dialplan show "+ctx)
            if reload.returncode or check.returncode or str(call_id) not in check.stdout or "AudioSocket" not in check.stdout:
                raise RuntimeError("temporary route not verified")
            verify_available()
            dial="0"+phone[3:]
            print("One authorized FAQ attempt submitted; no recording",flush=True)
            attempt=True
            pending=S.Popen([str(binary),"-C",str(conf),"-rx",f"channel originate PJSIP/{dial}@endpoint-2149 extension s@{ctx}"],env=env,stdin=S.DEVNULL,stdout=S.PIPE,stderr=S.PIPE,text=True)
            wait_end=time.monotonic()+40;sock=None
            while time.monotonic()<wait_end:
                try:sock,addr=listen.accept();break
                except socket.timeout:
                    if pending.poll() is not None and not channels():break
            listen.close();listen=None
            if sock is None:
                print("PILOT_RESULT=no_media_connection",flush=True);return
            try:pump=Pump(sock,call_id.bytes)
            except BaseException:sock.close();raise
            brain=StrictIntro(bank,model.intent,training_review=True,prior_interest_verified=False,question_collection_consent=False,typed_actions=False)
            started=time.monotonic()
            decision=introduction(pump,brain,asr,personal_intro,repeat_intro)
            if not brain.permission:
                print("PILOT_RESULT=no_permission",flush=True)
                print("PILOT_INTRO_REPEATED="+str(brain.repeats),flush=True)
                return
            bot=BotFrame(AudioRehearsal(brain,asr));bot.out=_frames(bank.pcm(decision.clip))
            while time.monotonic()-started<120 and not bot.closing_ready:
                try:_,frame=pump.next(.5)
                except socket.timeout:raise RuntimeError("live media timeout")
                except EOFError:break
                if pump.failed:raise RuntimeError("invalid live media")
                pump.send(bot(frame))
            print("PILOT_RESULT="+("permission_then_ended" if brain.permission and brain.ended else "permission_then_disconnected" if brain.permission else "no_permission"),flush=True)
            print("PILOT_TURN_COUNT="+str(brain.turns),flush=True)
        finally:
            if pump:pump.close()
            if bot:bot.close()
            if listen:listen.close()
            stop_process(pending)
            try:
                if active:
                    # Restore exact original even if the dedicated channel check/hangup fails.
                    try:
                        if attempt:
                            for chan in channels():
                                if re.fullmatch(r"PJSIP/endpoint-2149-[0-9a-f]+",chan):cli("channel request hangup "+chan)
                    finally:
                        replace(original)
                        if cli("dialplan reload").returncode or ext.read_bytes()!=original:
                            raise RuntimeError("previous dialplan restoration not verified")
                        print("PILOT_EXACT_PREVIOUS_DIALPLAN_RESTORED",flush=True)
            finally:
                if model:model.close()
                print("PILOT_NO_RECORD_NO_LISTEN_NO_JOIN_NO_RETRY",flush=True)

def interrupted(*_):raise KeyboardInterrupt()
if __name__=="__main__":
    signal.signal(signal.SIGTERM,interrupted)
    try:main()
    except BaseException:
        print("PILOT_ABORTED_FAIL_CLOSED",flush=True);sys.exit(1)
