"""CI-only actual Local Asterisk transport with deterministic fixture receipts.
No actual human/ASR decision is simulated as production proof. PCM markers are
not speech or user recordings; the test maps exact synthetic marker bytes to
known fixture text only. No SIP, external routes, microphones, or Staff data.
"""
import base64, hashlib, json, os, re, shutil, socket, struct, subprocess as S
import tempfile, threading, time, uuid
from pathlib import Path
from unittest.mock import patch
from live_media_relay import Relay,Denied
from live_media_relay_server import server_factory
from live_audiosocket_adapter import UnixWorker,UnixWorkerConnection,packet,read_packet,mix
from synthetic_spoken_socket_pump import Pump,play_complete,collect_single,send_pcm,receive_notice,ZERO,FRAME
from combined_media_observer import CombinedObserver
from recording_v2 import RecordingSessionV2
from recording_vault_v2 import PrivateRecordingVault,AuthenticatedOwner,AccessDenied
from rose_media_bridge import RecordingWitness
from spoken_consent import SpokenConsentStage,SpokenUtterance

ROOT=Path("/")
BIN=Path("/usr/sbin/asterisk")
ENV=dict(os.environ)
MODULE_DIR=next(ROOT.glob("usr/lib/**/app_audiosocket.so")).parent

def wait_for(cond,timeout=5):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        result=cond()
        if result:return result
        time.sleep(.02)
    raise RuntimeError("synthetic check timed out")

def put(path,data):
    path.write_text(data);path.chmod(0o600)

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return s.getsockname()[1]

class Ami:
    """Synthetic instance only; strips all event fields not needed for test."""
    def __init__(self,port,secret):
        self.conn=socket.create_connection(("127.0.0.1",port),timeout=2)
        self.conn.settimeout(.12)
        self.events=[];self.pongs=set();self.lock=threading.RLock();self.ping_lock=threading.Lock();self.alive=True;self.login=False;self.buf=b""
        self.conn.sendall(("Action: Login\r\nUsername: synthetic\r\nSecret: "+secret+"\r\nEvents: on\r\n\r\n").encode())
        self.thread=threading.Thread(target=self.read,daemon=True);self.thread.start()
        wait_for(lambda:self.login,3)
    def read(self):
        allowed={"Response","ActionID","Ping","Event","Channel","Context","Uniqueid","Direction","Digit","UserEvent","Kind","SHA","UUID","Listen","Join","Record"}
        try:
            while self.alive:
                try:data=self.conn.recv(4096)
                except socket.timeout:continue
                if not data:break
                self.buf+=data
                if len(self.buf)>32768:break
                while b"\r\n\r\n" in self.buf:
                    raw,self.buf=self.buf.split(b"\r\n\r\n",1)
                    fields={}
                    for line in raw.decode("ascii",errors="ignore").split("\r\n"):
                        if ": " in line:
                            k,v=line.split(": ",1)
                            if k in allowed:fields[k]=v
                    with self.lock:
                        if fields.get("Response")=="Success" and self.login is False:self.login=True
                        if fields.get("Ping")=="Pong" and fields.get("ActionID"):
                            self.pongs.add(fields["ActionID"])
                        if fields.get("Event") in {"Newchannel","DTMFBegin","DTMFEnd","Hangup","UserEvent"}:
                            if len(self.events)>=1000:self.alive=False;break
                            self.events.append(fields)
        except OSError:pass
        finally:self.alive=False
    def ping(self):
        with self.ping_lock:return self._ping()
    def _ping(self):
        if not self.alive or not self.login:return False
        action=secrets_token()
        try:self.conn.sendall(("Action: Ping\r\nActionID: "+action+"\r\n\r\n").encode())
        except OSError:return False
        limit=time.monotonic()+.35
        while time.monotonic()<limit:
            with self.lock:
                if action in self.pongs:self.pongs.remove(action);return True
            if not self.alive:return False
            time.sleep(.003)
        return False
    def snapshot(self):
        with self.lock:return list(self.events)
    def close(self):
        self.alive=False
        self.conn.close()
        self.thread.join(1)
def secrets_token():
    return uuid.uuid4().hex

class Manager:
    def __init__(self,path,token):
        self.path=path;self.token=token
    def exchange(self,action,params):
        c=UnixWorkerConnection(self.path)
        try:
            payload=json.dumps({"action":action,"params":params})
            c.request("POST","/exchange",body=payload,headers={"Authorization":"Bearer "+self.token,"Content-Type":"application/json"})
            response=c.getresponse();body=json.loads(response.read(8193))
            if response.status!=200 or not body.get("ok"):raise Denied("Manager access unavailable")
            return body["result"]
        finally:c.close()



class SpokenLab:
    CASES=("record","withdraw","decline")
    def __init__(self,p):
        self.p=p;self.proc=None;self.ami=None;self.secret=secrets_token()
        self.ids={k:uuid.uuid4() for k in self.CASES};self.peer_ids={k:uuid.uuid4() for k in self.CASES}
        for name in ("etc","run","log","db","var","spool","keys","agi","data"):
            (p/name).mkdir(mode=0o700)
        docs=next(iter(ROOT.glob("usr/share/**/core-en_US.xml")),None)
        if docs is None:docs=next(iter(Path("/usr/share").glob("asterisk/**/core-en_US.xml")),None)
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



# Fixed raw PCM protocol test vectors; not synthetic speech or a reproduced recording.
MARK=bytes([3,3])*160
ACK=bytes([5,5])*160
NACK=bytes([7,7])*160
CALLER=bytes([2,2])*160
BOT=bytes([1,1])*160
RECORD_NOTICE=MARK*8
LISTEN_NOTICE=MARK*10
WITHDRAWAL_NOTICE=MARK*12
RECORD_SHA=hashlib.sha256(RECORD_NOTICE).hexdigest()
LISTEN_SHA=hashlib.sha256(LISTEN_NOTICE).hexdigest()
WITHDRAWAL_SHA=hashlib.sha256(WITHDRAWAL_NOTICE).hexdigest()

def deliver(pump,peer,notice):
    errors=[]
    def recv():
        try:receive_notice(peer,notice)
        except Exception:errors.append(True)
    t=threading.Thread(target=recv,daemon=True);t.start()
    completed,overlap=play_complete(pump,notice)
    t.join(3)
    if errors or overlap or t.is_alive():raise RuntimeError("fixture marker not delivered")
    return completed

def ask(pump,peer,stage,notice,fixture,complete=None):
    # Peer receives the exact notice marker, then responds from the same
    # synthetic Local leg. The test-only classifier checks byte equality.
    errors=[]
    def respond():
        try:
            receive_notice(peer,notice)
            time.sleep(.26)
            send_pcm(peer,fixture*8+ZERO*24)
        except Exception:errors.append(True)
    t=threading.Thread(target=respond,daemon=True);t.start()
    completed,overlap=play_complete(pump,notice)
    if not ((complete(hashlib.sha256(notice).hexdigest(),completed)) if complete else stage.prompt_completed(completed,hashlib.sha256(notice).hexdigest())):
        raise RuntimeError("fixture disclosure stage not verified")
    audio,has_turn,first,last=collect_single(pump,completed)
    t.join(3)
    if errors or t.is_alive() or not has_turn or overlap or fixture*3 not in audio:
        raise RuntimeError("fixture response/identity not witnessed")
    known="بله" if fixture==ACK else "نه" if fixture==NACK else ""
    return SpokenUtterance(stage.call_uuid,stage.uniqueid,stage.purpose,known,(1.,),first,last,True,stage.stage_id,True)

def pair_media(pump,peer,ob,lab,*,record_ok,listen_ok,manager=None,call=None,key=None,caller=CALLER,bot=BOT):
    # Retrieve real caller frames from Asterisk and return the distinct bot
    # frame to the actual peer, observing only a successfully sent frame.
    pump.begin();pump.end()
    send_pcm(peer,caller*5)
    matched=None;deadline=time.monotonic()+2
    while time.monotonic()<deadline:
        _,frame=pump.next()
        if frame==caller:matched=frame;break
    if matched is None:raise RuntimeError("actual Local caller PCM missing")
    if not lab.ami.ping():raise RuntimeError("exact Local control no longer healthy")
    stamp=time.monotonic();ob.heartbeat(stamp,control_ok=True,media_ok=not pump.failed,asr_ok=True)
    pump.send(bot)
    result=ob.after_send(matched,bot,time.monotonic())
    if result!=(record_ok,listen_ok):raise RuntimeError("unexpected recording/listening consent state")
    receive_notice(peer,bot)
    if listen_ok:
        frames=manager.exchange("exchange",{"call_id":call,"manager":"42","key":key})["frames"]
        if [base64.b64decode(f) for f in frames]!=[mix(caller,bot)]:
            raise RuntimeError("the actual two-way Local media did not reach listener")
    return result

def denied(fn):
    try:fn()
    except (Denied,AccessDenied):return
    raise RuntimeError("unauthorized access succeeded")

def run_case(lab,case,worker,manager,vault,owner,*,paired=None,assistant="rose",barrier=None,peer_credentials=None):
    pump,peer,uid=paired if paired else lab.pair(case);au=lab.ids[case]
    def own_available():return [c for c in manager.exchange("available",{}) if c["assistant"]==assistant]
    # Different media bytes per Local call; matching another call cannot pass.
    caller,bot={"rose":(CALLER,BOT),"yasaman":(bytes([4,4])*160,bytes([6,6])*160),"camellia":(bytes([8,8])*160,bytes([10,10])*160)}[assistant]
    ob=None
    try:
        record=RecordingSessionV2(au,uid,True,mode="synthetic")
        ob=CombinedObserver(record,worker,assistant,mode="synthetic",listen_prompt_sha=LISTEN_SHA)
        assert ob.after_send(CALLER,BOT,time.monotonic())==(False,False)
        assert own_available()==[]
        assert record.begin_offer().recording=="pending"
        deliver(pump,peer,WITHDRAWAL_NOTICE)
        assert record.withdrawal_notice_complete(WITHDRAWAL_SHA)
        answer=ask(pump,peer,record.stage,RECORD_NOTICE,NACK if case=="decline" else ACK,complete=record.prompt_complete)
        # ask has witnessed the exact marker through the recording session.
        record_result=record.accept_response(answer,time.monotonic(),control_ok=lab.ami.ping(),media_ok=not pump.failed,independent_asr_ok=True)
        assert record_result.continue_conversation
        assert record_result.recording==("declined" if case=="decline" else "granted")
        # Actual separate listening marker and fresh affirmative/negative.
        stage=SpokenConsentStage(au,uid,"listen",LISTEN_SHA)
        done=threading.Event()
        def refresh():
            while not done.is_set():
                ob.heartbeat(time.monotonic(),control_ok=lab.ami.ping(),media_ok=not pump.failed,asr_ok=True)
                done.wait(.1)
        monitor=threading.Thread(target=refresh,daemon=True);monitor.start()
        try:answer=ask(pump,peer,stage,LISTEN_NOTICE,NACK if case=="decline" else ACK)
        finally:done.set();monitor.join(1)
        if monitor.is_alive():raise RuntimeError("synthetic control refresh did not stop")
        listen=stage.decide(answer,time.monotonic())
        granted=case!="decline"
        if granted:
            assert listen.receipt is not None
            assert ob.listen(listen.receipt,time.monotonic(),control_ok=lab.ami.ping(),media_ok=not pump.failed,asr_ok=True)
            item=own_available()[0];assert item["can_listen"] and not item["can_join"]
            call=item["call_id"];key=manager.exchange("connect",{"call_id":call,"manager":"42","mode":"listen"})["manager_key"]
            denied(lambda:manager.exchange("exchange",{"call_id":call,"manager":"43","key":key}))
        else:
            assert listen.receipt is None
            call=key=None
            assert own_available()==[]
        if barrier:
            if granted:peer_credentials[assistant]=(call,key)
            ready=threading.Event()
            def keep_alive():
                while not ready.is_set():
                    ob.heartbeat(time.monotonic(),control_ok=lab.ami.ping(),media_ok=not pump.failed,asr_ok=True)
                    ready.wait(.1)
            stage_t=threading.Thread(target=keep_alive,daemon=True);stage_t.start()
            try:barrier.wait(timeout=7)
            finally:ready.set();stage_t.join(1)
            if stage_t.is_alive():raise RuntimeError("parallel permission monitor did not stop")
            if granted:
                for other,(other_id,other_key) in peer_credentials.items():
                    if other!=assistant:
                        assert call!=other_id and key!=other_key
                        denied(lambda:manager.exchange("exchange",{"call_id":other_id,"manager":"42","key":key}))
            else:assert not own_available()
        for _ in range(8):pair_media(pump,peer,ob,lab,record_ok=granted,listen_ok=granted,manager=manager,call=call,key=key,caller=caller,bot=bot)
        if case=="withdraw":
            # Actual same-leg marker delivered to the media socket, mapped to
            # explicit withdrawal fixture; continuing media must not end call.
            pump.begin();pump.end()
            start=time.monotonic();send_pcm(peer,NACK*6)
            end=None;deadline=time.monotonic()+2
            while time.monotonic()<deadline:
                stamp,frame=pump.next()
                if frame==NACK:end=stamp;break
            if end is None:raise RuntimeError("withdrawal fixture missing")
            now=time.monotonic()
            u=SpokenUtterance(au,uid,"withdrawal","ضبط نکنید",(1.,1.),start,min(now,max(end,start+.001)),True,None,True)
            assert ob.observe(u,now)
            assert record.recorder.data==bytearray()
            assert own_available()==[]
            denied(lambda:manager.exchange("exchange",{"call_id":call,"manager":"42","key":key}))
            pair_media(pump,peer,ob,lab,record_ok=False,listen_ok=False,caller=caller,bot=bot)
            print("LOCAL_WITHDRAWAL_REVOKED_AND_CONVERSATION_CONTINUED",flush=True)
        if case=="decline":
            assert record.recorder is None
            print("LOCAL_REFUSAL_NO_RECORD_NO_LISTEN_CONVERSATION_ALIVE",flush=True)
        # Exact same-Uniqueid normal end observed over authenticated read-only AMI.
        if not lab.ami.ping():raise RuntimeError("control unavailable before Hangup")
        ob.heartbeat(time.monotonic(),control_ok=True,media_ok=not pump.failed,asr_ok=True)
        peer.sendall(packet(0))
        wait_for(lambda:any(e.get("Event")=="Hangup" and e.get("Uniqueid")==uid for e in lab.ami.snapshot()),1)
        result=ob.finish(RecordingWitness(au,uid,"Hangup"),time.monotonic(),normal_end=True,pending_asr=False,vault=vault,owner_id="42")
        assert own_available()==[]
        if case=="record":
            assert result.recording=="sealed"
            data=vault.read(owner,au)
            assert data.startswith(b"OggS") and len(data)>0
            raw=(vault.dir/(au.hex+".sealed")).read_bytes()
            assert not raw.startswith(b"OggS") and data not in raw
            denied(lambda:vault.read(AuthenticatedOwner("43",object()),au))
            # Verify the actual archived container is decodable, no disk playback.
            check=S.run(["ffmpeg","-nostdin","-v","error","-i","pipe:0","-f","null","-"],input=data,capture_output=True,timeout=10)
            assert check.returncode==0
            print("LOCAL_TWO_WAY_PCM_OWNER_LISTEN_ENCRYPTED_OPUS_READ_VERIFIED",flush=True)
        else:
            assert result.recording=="discarded"
            denied(lambda:vault.read(owner,au))
    finally:
        if ob:ob.stop_listen()
        peer.close();pump.close()

def main():
    os.umask(0o077)
    assert os.environ.get("GL_SYNTHETIC_LOCAL_ONLY")=="1"
    with tempfile.TemporaryDirectory(prefix="combined-local-") as td:
        p=Path(td);v=p/"vault";v.mkdir(mode=0o700)
        owner=AuthenticatedOwner("42",object())
        vault=PrivateRecordingVault(v,os.urandom(32),lambda actor,*_:actor is owner,mode="synthetic")
        lab=SpokenLab(p)
        relay=Relay(enabled=True)
        wt=uuid.uuid4().hex+uuid.uuid4().hex;mt=uuid.uuid4().hex+uuid.uuid4().hex
        Server,Handler=server_factory(relay,wt,mt);sock=str(p/"relay.sock")
        service=Server(sock,Handler);os.chmod(sock,0o600)
        t=threading.Thread(target=service.serve_forever,daemon=True);t.start()
        manager=Manager(sock,mt);worker=UnixWorker(sock,wt)
        try:
            lab.launch()
            # These exact markers are fixture notices, *not* real spoken
            # prompts or production ASR. The production digests stay unchanged.
            with patch("recording_v2.NOTICE_SHA",RECORD_SHA),patch("recording_v2.WITHDRAWAL_SHA",WITHDRAWAL_SHA):
                if os.environ.get("GL_SYNTHETIC_THREE_LINE")=="1":
                    pairs={case:lab.pair(case) for case in lab.CASES}
                    assert len({p[2] for p in pairs.values()})==3
                    assert all(not pump.closed for pump,_,_ in pairs.values())
                    barrier=threading.Barrier(3);credentials={};errors=[]
                    voices=dict(zip(lab.CASES,("rose","yasaman","camellia")))
                    def run_one(case):
                        try:run_case(lab,case,worker,manager,vault,owner,paired=pairs[case],assistant=voices[case],barrier=barrier,peer_credentials=credentials)
                        except Exception as e:
                            errors.append((case,type(e).__name__,str(e)))
                            barrier.abort()
                    threads=[threading.Thread(target=run_one,args=(case,),daemon=True) for case in lab.CASES]
                    for worker_thread in threads:worker_thread.start()
                    for worker_thread in threads:worker_thread.join(20)
                    if errors or any(worker_thread.is_alive() for worker_thread in threads):
                        raise RuntimeError("parallel local fixture failed: "+str(errors))
                    assert len(credentials)==2
                    assert manager.exchange("available",{})==[]
                    print("THREE_PARALLEL_LOCAL_ASSISTANTS_ISOLATED_MEDIA_AND_CROSS_CALL_KEYS_DENIED",flush=True)
                else:
                    for case in lab.CASES:run_case(lab,case,worker,manager,vault,owner)
            print("SYNTHETIC_ASTERISK_LOCAL_ONLY_NO_REAL_CALLS_OR_PATIENT_DATA",flush=True)
        finally:
            lab.close();service.shutdown();service.server_close();t.join(2)

if __name__=="__main__":main()
