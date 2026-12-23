"""Actual disposable Local Asterisk spoken yes/no consent lab, no SIP.
Single synthetic peer is the only known speaker; never assert that for real callers.
"""
import base64, hashlib, json, math, os, re, shutil, socket, struct, subprocess as S
import tempfile, threading, time, uuid
from pathlib import Path
from integrated_local_lab import Ami,Manager,clean_pcm,actual_fragment,secrets_token
from test_local_asterisk_lab import ROOT,BIN,ENV,MODULE_DIR,wait_for,put,free_port
from live_media_relay import Relay,Denied
from live_media_relay_server import server_factory
from live_audiosocket_adapter import serve_connected,UnixWorker,packet,read_packet,mix
from synthetic_spoken_socket_pump import Pump,AdapterSocket,play_complete,collect_single,send_pcm,receive_notice,ZERO,FRAME,voiced
from rose_advanced import BASE,SpeechBank,Rehearsal,VoskInput,AudioRehearsal
from rose_media_bridge import BotFrame,ConsentRecorder,RecordingWitness,upsample
from spoken_consent import SpokenConsentStage,SpokenUtterance,SpokenConsentReceipt,SpokenPermissionGuard,transcribe_spoken

class SpokenLab:
    CASES=("record","join","deny","ambiguous","noise")
    def __init__(self,p):
        self.p=p;self.proc=None;self.ami=None;self.secret=secrets_token()
        self.ids={k:uuid.uuid4() for k in self.CASES};self.peer_ids={k:uuid.uuid4() for k in self.CASES}
        for name in ("etc","run","log","db","var","spool","keys","agi","data"):
            (p/name).mkdir(mode=0o700)
        docs=next(iter(ROOT.glob("usr/share/**/core-en_US.xml")),None)
        if docs is None:docs=next(iter((Path.home()/".local/greenlife-sip-service-20261222").glob("**/core-en_US.xml")),None)
        if docs is None:raise RuntimeError("Missing packaged XML")
        target=p/"data/documentation";target.mkdir(mode=0o700)
        for source in docs.parent.glob("*.xml"):
            if source.is_file():shutil.copy2(source,target/source.name)
        put(p/"etc/stasis.conf","[threadpool]\ninitial_size=1\nmax_size=5\n[declined_message_types]\n")
        self.media,self.peer=socket.socket(),socket.socket()
        for s in (self.media,self.peer):s.bind(("127.0.0.1",0));s.listen(1);s.settimeout(10)
        port=self.media.getsockname()[1];peerport=self.peer.getsockname()[1];self.amiport=free_port()
        self.conf=p/"etc/asterisk.conf";self.log=p/"asterisk-launch.log"
        put(self.conf,"[directories]\n"+"\n".join(f"{k} => {v}" for k,v in {
            "astetcdir":p/"etc","astmoddir":MODULE_DIR,"astvarlibdir":p/"var","astdbdir":p/"db","astkeydir":p/"keys",
            "astdatadir":p/"data","astagidir":p/"agi","astspooldir":p/"spool","astrundir":p/"run","astlogdir":p/"log","astsbindir":BIN.parent}.items())+
            "\n[options]\nnofork=yes\nverbose=0\ndebug=0\n[files]\nastctl=asterisk.ctl\nastctlpermissions=0600\n")
        modules=("pbx_config","res_clioriginate","res_timing_timerfd","res_audiosocket","app_audiosocket","format_sln")
        if any(not (MODULE_DIR/(mod+".so")).is_file() for mod in modules):raise RuntimeError("Missing local modules")
        put(p/"etc/modules.conf","[modules]\nautoload=no\n"+"\n".join("load => "+m+".so" for m in modules)+"\n")
        put(p/"etc/logger.conf","[general]\n[logfiles]\nconsole => warning,error\n")
        put(p/"etc/manager.conf",f"[general]\nenabled=yes\nwebenabled=no\nport={self.amiport}\nbindaddr=127.0.0.1\ndisplayconnects=no\n[synthetic]\nsecret={self.secret}\nread=system,call,dtmf,user\nwrite=none\ndeny=0.0.0.0/0.0.0.0\npermit=127.0.0.1/255.255.255.255\n")
        media=["[general]","static=yes","writeprotect=yes","[gl-media]"];peer=["[gl-peer]"]
        for case in self.CASES:
            for arr,key,pno in ((media,self.ids[case],port),(peer,self.peer_ids[case],peerport)):
                arr.extend((f"exten => {case},1,Answer()",f" same => n,AudioSocket({key},127.0.0.1:{pno})"," same => n,Hangup()"))
        put(p/"etc/extensions.conf","\n".join(media+peer)+"\n")
    def cli(self,command):
        r=S.run([str(BIN),"-C",str(self.conf),"-rx",command],env=ENV,capture_output=True,text=True,timeout=4)
        if r.returncode:raise RuntimeError("Temporary CLI unavailable")
        return r.stdout
    def launch(self):
        with self.log.open("wb") as f:self.proc=S.Popen([str(BIN),"-f","-vv","-C",str(self.conf)],env=ENV,stdin=S.DEVNULL,stdout=f,stderr=S.STDOUT,start_new_session=True)
        def ready():
            if self.proc.poll() is not None:raise RuntimeError("Temporary Asterisk startup failed")
            return (self.p/"run/asterisk.ctl").is_socket()
        wait_for(ready,12)
        if re.search(r"\bchan_(pjsip|sip|iax2|dahdi)\.so\b",self.cli("module show like chan_")):raise RuntimeError("Unexpected channel driver")
        self.ami=Ami(self.amiport,self.secret)
        if not self.ami.ping():raise RuntimeError("Read-only AMI ping failed")
    def pair(self,case):
        if case not in self.CASES:raise ValueError()
        self.cli(f"channel originate Local/{case}@gl-media/n extension {case}@gl-peer")
        side,_=self.media.accept();peer,_=self.peer.accept()
        pump=Pump(side,self.ids[case].bytes);peer.settimeout(.5)
        if read_packet(peer)!=(1,self.peer_ids[case].bytes):raise RuntimeError("Wrong synthetic peer UUID")
        match=wait_for(lambda:next((e for e in self.ami.snapshot() if e.get("Event")=="Newchannel" and re.fullmatch(r"Local/"+case+r"@gl-media-[0-9a-f]+;2",e.get("Channel",""))),None),3)
        return pump,peer,match["Uniqueid"]
    def close(self):
        if self.ami:self.ami.close()
        self.media.close();self.peer.close()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(timeout=5)
            except S.TimeoutExpired:self.proc.kill();self.proc.wait(timeout=3)
        print("SPOKEN_LOCAL_TEMP_ASTERISK_STOPPED",flush=True)

def announce_withdrawal(pump,peer,notice):
    errors=[]
    def receive():
        try:receive_notice(peer,notice)
        except Exception:errors.append(True)
    t=threading.Thread(target=receive,daemon=True);t.start()
    _,overlap=play_complete(pump,notice)
    t.join(3)
    if t.is_alive() or errors or overlap:raise RuntimeError("Withdrawal notice not fully delivered")

def ask(pump,peer,uid,call_uuid,purpose,notice,sha,fixture,asr,*,single_fixture=True):
    stage=SpokenConsentStage(call_uuid,uid,purpose,sha)
    errors=[]
    def respond():
        try:
            receive_notice(peer,notice)
            time.sleep(.25)
            send_pcm(peer,fixture+ZERO*25)
        except Exception:errors.append(True)
    t=threading.Thread(target=respond,daemon=True);t.start()
    completed,overlap=play_complete(pump,notice)
    stage.prompt_completed(completed,sha)
    audio,has_turn,first,last=collect_single(pump,completed)
    t.join(3)
    if t.is_alive() or errors:raise RuntimeError("Synthetic prompt receive/response failed")
    text,confidence=transcribe_spoken(upsample(audio),asr.model) if audio else ("",())
    utterance=SpokenUtterance(call_uuid,uid,purpose,text,confidence,first or completed,last or completed,
        has_turn and not overlap,stage.stage_id,single_remote_turn_verified=single_fixture and has_turn and not overlap)
    decision=stage.decide(utterance,time.monotonic())
    print("SPOKEN_"+purpose.upper()+"_OUTCOME="+decision.status,flush=True)
    return decision

def pcm8(path):
    data=S.run(["ffmpeg","-nostdin","-v","error","-i",str(path),"-ac","1","-ar","8000","-f","s16le","pipe:1"],capture_output=True,timeout=15)
    if data.returncode or not data.stdout:raise RuntimeError("Synthetic fixture conversion failed")
    return data.stdout

def run_media(lab,case,pump,peer,uid,listen,other,assets,manifest,asr,bank,worker,manager):
    """Actual Local media after spoken receipt; synthetic data and manager only."""
    import concurrent.futures
    au=lab.ids[case]
    guard=SpokenPermissionGuard(au,uid)
    assert guard.heartbeat(au,uid,time.monotonic(),control_ok=lab.ami.ping(),media_ok=True,asr_monitor_ok=True)
    recorder=None
    if case=="record":
        recorder=ConsentRecorder(au,uid,manifest["record_notice.wav"],lambda:guard.current(time.monotonic()),consent_mode="spoken")
        assert recorder.event(RecordingWitness(au,uid,"prompt-completed",prompt_sha=manifest["record_notice.wav"]))
        assert recorder.grant_spoken(other.receipt,time.monotonic())
    receipt=SpokenConsentReceipt(listen.receipt,other.receipt if case=="join" else None,join_announced=(case=="join"))
    # Actual caller-only ASR withdrawal observation continues even when BotFrame is suspended by join.
    executor=concurrent.futures.ThreadPoolExecutor(max_workers=1)
    incoming=bytearray();start=None;end=None;quiet=0;pending=None
    control_offset=len(lab.ami.snapshot());last_ping=time.monotonic()
    revoked=False;hangup=False
    decisions=[]
    class Observed(AudioRehearsal):
        def turn(self,pcm):
            d,out=super().turn(pcm);decisions.append((d.intent,d.clip));return d,out
    bot=BotFrame(Observed(Rehearsal(bank,lambda _: "unknown"),asr))
    def permission():
        nonlocal control_offset,last_ping,pending,revoked,hangup
        now=time.monotonic();events=lab.ami.snapshot()
        for e in events[control_offset:]:
            if e.get("Uniqueid")==uid and e.get("Event")=="Hangup":
                if recorder and not hangup:recorder.event(RecordingWitness(au,uid,"Hangup"))
                hangup=True
        control_offset=len(events)
        if pending:
            future,t0,t1=pending
            if future.done():
                try:
                    text,conf=future.result()
                    turn=SpokenUtterance(au,uid,"withdrawal",text,conf,t0,t1,True,None,single_remote_turn_verified=True)
                    if not guard.observe(turn,now):
                        revoked=True
                        if recorder:recorder.revoke()
                except Exception:
                    revoked=True;guard.stop()
                    if recorder:recorder.revoke()
                pending=None
            elif now-t1>1.6:
                guard.stop();revoked=True
                if recorder:recorder.revoke()
        if hangup or not lab.ami.alive:guard.stop()
        if now-last_ping>=.25:
            valid=lab.ami.ping()
            guard.heartbeat(au,uid,time.monotonic(),control_ok=valid and not hangup,media_ok=not pump.failed,asr_monitor_ok=not revoked)
            last_ping=time.monotonic()
        return guard.current(time.monotonic())
    def after(in_pcm,out_pcm):
        nonlocal start,end,quiet,pending,revoked
        now=time.monotonic()
        if voiced(in_pcm):
            if start is None:start=now
            end=now+.02;quiet=0
        elif start is not None:quiet+=1
        if start is not None:
            incoming.extend(in_pcm)
            if quiet>=20 or len(incoming)>=FRAME*200:
                if pending is not None:guard.stop();revoked=True
                else:
                    t1=min(end or now,now)
                    if t1<=start:t1=now
                    pending=(executor.submit(transcribe_spoken,upsample(bytes(incoming)),asr.model),start,t1)
                incoming.clear();start=end=None;quiet=0
        if recorder:recorder.append(in_pcm,out_pcm)
    adapter=threading.Thread(target=serve_connected,args=(AdapterSocket(pump),worker,receipt,"rose",bot,permission),
         kwargs={"after_send":after},daemon=True)
    adapter.start()
    mode="listen" if case=="record" else "join"
    entry=wait_for(lambda:next((c for c in manager.exchange("available",{}) if c.get("can_"+mode)),None),3)
    cid=entry["call_id"];key=manager.exchange("connect",{"call_id":cid,"manager":"42","mode":mode})["manager_key"]
    peer_output=bytearray();manager_output=bytearray();reader_done=threading.Event();errors=[]
    def read_peer():
        try:
            while not reader_done.is_set():
                try:kind,data=read_packet(peer)
                except socket.timeout:continue
                if kind==0:break
                if kind!=16:raise RuntimeError("bad peer media")
                peer_output.extend(data)
                if len(peer_output)>320000:raise RuntimeError("bounded peer capture exceeded")
        except (EOFError,OSError):pass
        except Exception:errors.append(True)
    reader=threading.Thread(target=read_peer,daemon=True);reader.start()
    def peer_send():
        try:
            if case=="record":
                data=ZERO*60+pcm8(assets/"caller_areh.wav")+ZERO*450
            else:
                data=ZERO*100+pcm8(assets/"caller_no.wav")+ZERO*70
            send_pcm(peer,data)
            if case=="record":peer.sendall(packet(0))
        except OSError:pass
    tx=threading.Thread(target=peer_send,daemon=True);tx.start()
    tone=struct.pack("<160h",*(int(6000*math.sin(2*math.pi*733*i/8000)) for i in range(160)))
    deadline=time.monotonic()+24
    try:
        while adapter.is_alive() and time.monotonic()<deadline:
            params={"call_id":cid,"manager":"42","key":key}
            if case=="join":params["mic"]=[base64.b64encode(tone).decode()]*3
            try:result=manager.exchange("exchange",params)
            except Denied:break
            for frame in result["frames"]:manager_output.extend(base64.b64decode(frame))
            time.sleep(.06)
    finally:
        adapter.join(3)
        if adapter.is_alive():
            guard.stop();adapter.join(2)
            raise RuntimeError("Adapter did not stop")
        reader_done.set();tx.join(3);reader.join(1);bot.close()
        executor.shutdown(wait=False,cancel_futures=True)
    if errors:raise RuntimeError("Synthetic peer media failed")
    if case=="record":
        wait_for(lambda:any(e.get("Event")=="Hangup" and e.get("Uniqueid")==uid for e in lab.ami.snapshot()),3)
        permission()
        if not any(clip=="intro" for _,clip in decisions):raise RuntimeError("Actual BotFrame expected intro missing")
        hello=bank.pcm("intro")
        if not actual_fragment(bytes(peer_output),hello):raise RuntimeError("Expected actual Rose reply absent")
        half=b"".join(mix(ZERO,hello[i:i+FRAME].ljust(FRAME,b"\0")) for i in range(0,len(hello),FRAME))
        if not actual_fragment(bytes(manager_output),half):raise RuntimeError("Manager listen audio absent")
        ogg=recorder.export_ogg_opus()
        if not ogg.startswith(b"OggS") or not hangup:raise RuntimeError("No trusted synthetic post-Hangup recording")
        print("SPOKEN_LOCAL_BOTFRAME_ROSE_INTRO_MANAGER_LISTEN_AND_RECORDING_MEMORY_OPUS_VERIFIED",flush=True)
        ogg=b""
    else:
        if not actual_fragment(bytes(peer_output),tone*4):raise RuntimeError("Manager synthetic PCM did not reach Local peer")
        if not revoked or guard.current(time.monotonic()):raise RuntimeError("Spoken withdrawal did not revoke the join")
        try:manager.exchange("exchange",{"call_id":cid,"manager":"42","key":key});raise RuntimeError("Revoked manager media still available")
        except Denied:pass
        print("SPOKEN_LOCAL_MANAGER_JOIN_PCM_AND_INDEPENDENT_VOICE_OPTOUT_VERIFIED",flush=True)
    peer_output.clear();manager_output.clear()

def main():
    os.umask(0o077)
    assets=Path(os.environ["GL_LAB_ASSETS"]);manifest=json.loads((assets/"manifest.json").read_text())
    required={k+".wav" for k in BASE}|{"listen_notice.wav","join_notice.wav","record_notice.wav","withdrawal_notice.wav","join_announcement.wav","caller_yes.wav","caller_no.wav","caller_ambiguous.wav","caller_areh.wav"}
    if not required<=set(manifest):raise RuntimeError("Missing natural spoken fixture")
    for name in required:
        if hashlib.sha256((assets/name).read_bytes()).hexdigest()!=manifest[name]:raise RuntimeError("Natural asset digest mismatch")
    notices={mode:clean_pcm(assets/(mode+"_notice.wav")) for mode in ("listen","join","record","withdrawal")}
    asr=VoskInput(Path.home()/".local/share/greenlife-voice-pilot/asr-20261223/vosk-model-small-fa-0.42")
    bank=SpeechBank({k:assets/(k+".wav") for k in BASE},{k:manifest[k+".wav"] for k in BASE})
    yes,no,ambiguous=map(pcm8,[assets/"caller_yes.wav",assets/"caller_no.wav",assets/"caller_ambiguous.wav"])
    noise=struct.pack("<16000h",*(int(4000*math.sin(i*1.393)) for i in range(16000)))
    with tempfile.TemporaryDirectory(prefix="gl-live-spoken-") as td:
        lab=SpokenLab(Path(td))
        relay=Relay(enabled=True);wt=secrets_token()+secrets_token();mt=secrets_token()+secrets_token()
        server,handler=server_factory(relay,wt,mt);path=str(Path(td)/"relay.sock")
        service=server(path,handler);os.chmod(path,0o600)
        relay_thread=threading.Thread(target=service.serve_forever,daemon=True);relay_thread.start()
        worker=UnixWorker(path,wt);manager=Manager(path,mt)
        try:
            lab.launch()
            # Separate actual Local calls; no relay is opened for denial/ambiguity/noise.
            for case,response,expected in (("deny",no,False),("ambiguous",ambiguous,False),("noise",noise,False),("record",yes,True)):
                pump,peer,uid=lab.pair(case)
                try:
                    announce_withdrawal(pump,peer,notices["withdrawal"])
                    answer=ask(pump,peer,uid,lab.ids[case],"listen",notices["listen"],manifest["listen_notice.wav"],response,asr,single_fixture=(case!="noise"))
                    if bool(answer.receipt)!=expected:raise RuntimeError("Strict natural consent outcome mismatch in "+case)
                    if expected:
                        answer2=ask(pump,peer,uid,lab.ids[case],"record",notices["record"],manifest["record_notice.wav"],yes,asr)
                        if not answer2.receipt:raise RuntimeError("Independent spoken recording grant missing")
                        run_media(lab,case,pump,peer,uid,answer,answer2,assets,manifest,asr,bank,worker,manager)
                        print("ACTUAL_LOCAL_SPOKEN_LISTEN_AND_RECORD_RECEIPTS_VERIFIED",flush=True)
                    else:print("ACTUAL_LOCAL_SPOKEN_"+case.upper()+"_NO_CONSENT",flush=True)
                finally:
                    peer.close();pump.close()
            pump,peer,uid=lab.pair("join")
            try:
                announce_withdrawal(pump,peer,notices["withdrawal"])
                listen=ask(pump,peer,uid,lab.ids["join"],"listen",notices["listen"],manifest["listen_notice.wav"],yes,asr)
                join=ask(pump,peer,uid,lab.ids["join"],"join",notices["join"],manifest["join_notice.wav"],yes,asr)
                if not listen.receipt or not join.receipt:raise RuntimeError("Independent spoken join grant missing")
                announce_withdrawal(pump,peer,clean_pcm(assets/"join_announcement.wav"))
                print("ACTUAL_LOCAL_FRESH_JOIN_ANNOUNCEMENT_DELIVERED",flush=True)
                run_media(lab,"join",pump,peer,uid,listen,join,assets,manifest,asr,bank,worker,manager)
                print("ACTUAL_LOCAL_SPOKEN_SEPARATE_JOIN_RECEIPT_VERIFIED",flush=True)
            finally:peer.close();pump.close()
            print("SPOKEN_LOCAL_NO_SIP_NO_EXTERNAL_CALL_NO_PRIVATE_DATA_NO_PRODUCTION_STATE",flush=True)
        except Exception:
            if lab.log.exists():
                for line in lab.log.read_text(errors="replace").splitlines()[-20:]:
                    print("SPOKEN_LAB_DIAGNOSTIC "+line.replace(lab.secret,"[REDACTED]").replace(str(lab.p),"[SYNTHETIC_TMP]")[:400],flush=True)
            raise
        finally:lab.close();service.shutdown();service.server_close();relay_thread.join(2)
if __name__=="__main__":main()
