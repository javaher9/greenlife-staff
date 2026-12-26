"""Synthetic-only integrated GreenLife Local Asterisk / BotFrame / relay lab.
Does not import phone dialing, production PBX config, Staff DB, or real data.
"""
import base64, hashlib, json, math, os, re, shutil, socket, struct, subprocess as S
import tempfile, threading, time, uuid, wave
from pathlib import Path
from test_local_asterisk_lab import ROOT,BIN,ARCH,ENV,MODULE_DIR,wait_for,put,free_port
from live_media_relay import Relay,Denied
from live_media_relay_server import server_factory
from live_audiosocket_adapter import ConsentReceipt,serve_connected,UnixWorker,UnixWorkerConnection,mix
from live_ami_optout import AmiPermissionGuard
from rose_advanced import BASE,SpeechBank,Rehearsal,VoskInput,AudioRehearsal,LocalIntent
from rose_media_bridge import BotFrame,ConsentRecorder,RecordingWitness

RATE=8000
FRAME=320
ZERO=bytes(FRAME)
MODULES=("pbx_config","res_clioriginate","res_timing_timerfd","res_audiosocket","app_audiosocket",
         "app_senddtmf","app_read","app_userevent","format_sln","format_wav","app_playback","res_speech","res_agi")
for module in MODULES:
    if not (MODULE_DIR/(module+".so")).is_file():raise RuntimeError("Missing synthetic module: "+module)

def clean_pcm(path):
    with wave.open(str(path),"rb") as f:
        if f.getnchannels()!=1 or f.getsampwidth()!=2 or f.getframerate()!=RATE or f.getcomptype()!="NONE":
            raise RuntimeError("Unexpected WAV format")
        return f.readframes(f.getnframes())

def wav(path,pcm):
    with wave.open(str(path),"wb") as f:
        f.setnchannels(1);f.setsampwidth(2);f.setframerate(RATE);f.writeframes(pcm)

def actual_fragment(haystack,needle):
    # Search several non-silent real PCM fragments, not just nonzero energy.
    for pos in range(0,max(0,len(needle)-FRAME*3),FRAME):
        fragment=needle[pos:pos+FRAME*3]
        if max(abs(x) for x in struct.unpack("<480h",fragment))>300 and fragment in haystack:return True
    return False

class Ami:
    """Synthetic instance only; strips all event fields not needed for test."""
    def __init__(self,port,secret):
        self.conn=socket.create_connection(("127.0.0.1",port),timeout=2)
        self.conn.settimeout(.12)
        self.events=[];self.pongs=set();self.lock=threading.RLock();self.alive=True;self.login=False;self.buf=b""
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

PEER_SCRIPT=r'''#!/usr/bin/python3
import sys,os,threading,select,signal,time
signal.signal(signal.SIGHUP,signal.SIG_IGN)
while True:
    x=sys.stdin.readline()
    if not x or not x.strip():break
captured=bytearray();stop=threading.Event()
def read_audio():
    os.set_blocking(3,False)
    while not stop.is_set():
        try:
            ready,_,_=select.select([3],[],[],.05)
            if ready:
                data=os.read(3,4096)
                if not data:break
                if len(captured)+len(data)<=1920000:captured.extend(data)
                else:break
        except OSError:break
thread=threading.Thread(target=read_audio);thread.start()
def cmd(text):
    print(text,flush=True)
    return sys.stdin.readline()
try:
    cmd("EXEC Playback "+sys.argv[1])
    if sys.argv[3]=="join":cmd("EXEC SendDTMF 2")
finally:
    time.sleep(.15)
    stop.set();thread.join(.5)
    with open(sys.argv[2],"wb") as f:f.write(captured)
    captured.clear()
'''

class Lab:
    def __init__(self,p,assets,manifest):
        self.p=p;self.proc=None;self.ami=None;self.secret=secrets_token()
        self.uuids={name:uuid.uuid4() for name in ("record","join")}
        for name in ("etc","run","log","db","var","spool","keys","agi","data"):
            (p/name).mkdir(mode=0o700)
        docs=next(iter(ROOT.glob("usr/share/**/core-en_US.xml")),None)
        if docs is None:docs=next(iter((Path.home()/".local/greenlife-sip-service-20261222").glob("**/core-en_US.xml")),None)
        if docs is None:raise RuntimeError("Missing packaged XML")
        target=p/"data/documentation";target.mkdir(mode=0o700)
        for source in docs.parent.glob("*.xml"):
            if source.is_file():shutil.copy2(source,target/source.name)
        put(p/"etc/stasis.conf","[threadpool]\ninitial_size=1\nmax_size=5\n[declined_message_types]\n")
        self.media=socket.socket();self.media.bind(("127.0.0.1",0));self.media.listen(1);self.media.settimeout(70)
        port=self.media.getsockname()[1];self.amiport=free_port()
        self.conf=p/"etc/asterisk.conf";self.log=p/"asterisk-launch.log"
        put(self.conf,"[directories]\n"+"\n".join(f"{k} => {v}" for k,v in {
            "astetcdir":p/"etc","astmoddir":MODULE_DIR,"astvarlibdir":p/"var","astdbdir":p/"db",
            "astkeydir":p/"keys","astdatadir":p/"data","astagidir":p/"agi","astspooldir":p/"spool",
            "astrundir":p/"run","astlogdir":p/"log","astsbindir":BIN.parent}.items())+
            "\n[options]\nnofork=yes\nverbose=0\ndebug=0\n[files]\nastctl=asterisk.ctl\nastctlpermissions=0600\n")
        put(p/"etc/modules.conf","[modules]\nautoload=no\n"+"\n".join("load => "+m+".so" for m in MODULES)+"\n")
        put(p/"etc/logger.conf","[general]\n[logfiles]\nconsole => warning,error\n")
        put(p/"etc/manager.conf",f"[general]\nenabled=yes\nwebenabled=no\nport={self.amiport}\nbindaddr=127.0.0.1\ndisplayconnects=no\n[synthetic]\nsecret={self.secret}\nread=system,call,dtmf,user\nwrite=none\ndeny=0.0.0.0/0.0.0.0\npermit=127.0.0.1/255.255.255.255\n")
        peer=p/"agi/peer.py";put(peer,PEER_SCRIPT);peer.chmod(0o700)
        # Actual same-voice notice WAVs are checksum verified on import.
        notices={}
        for kind in ("listen","join","record"):
            name=kind+"_notice.wav";shutil.copy2(assets/name,p/"data"/name)
            notices[kind]=(p/"data"/name, len(clean_pcm(p/"data"/name))/16000, manifest[name])
        # One known non-private caller utterance; embed silence in the synthetic peer fixture.
        raw=S.run(["ffmpeg","-nostdin","-v","error","-i",str(assets/"caller_hello.wav"),"-ac","1","-ar","8000","-f","s16le","pipe:1"],capture_output=True,timeout=15)
        if raw.returncode or not raw.stdout:raise RuntimeError("Synthetic caller format conversion failed")
        wav(p/"data/record-peer.wav",ZERO*100+raw.stdout+ZERO*450)
        wav(p/"data/join-peer.wav",ZERO*220)
        dollar=chr(36)
        local=["[general]","static=yes","writeprotect=yes","[gl-media]"]
        peers=["[gl-peer]"]
        for case,modes in (("record",("listen","record")),("join",("listen","join"))):
            au=self.uuids[case]
            local.append(f"exten => {case},1,Answer()")
            peers.append(f"exten => {case},1,Answer()")
            vals={"listen":"0","join":"0","record":"0"}
            for kind in modes:
                file,duration,sha=notices[kind]
                var=kind.upper()
                local += [f" same => n,Playback({file.with_suffix('')})",
                          f" same => n,GotoIf($[\"{dollar}{{PLAYBACKSTATUS}}\" != \"SUCCESS\"]?denied)",
                          f" same => n,UserEvent(Disclosure,Kind: {kind},SHA: {sha},UUID: {au})",
                          f" same => n,Read({var},,1,,1,5)",
                          f" same => n,GotoIf($[\"{dollar}{{{var}}}\" != \"1\"]?denied)"]
                vals[kind]=dollar+"{"+var+"}"
                peers += [f" same => n,Wait({duration+.55:.3f})"," same => n,SendDTMF(1)"," same => n,Wait(0.10)"]
            local += [f" same => n,UserEvent(SyntheticReceipt,UUID: {au},Listen: {vals['listen']},Join: {vals['join']},Record: {vals['record']})",
                      f" same => n,AudioSocket({au},127.0.0.1:{port})"," same => n,Hangup()"," same => n(denied),Hangup()"]
            peers += [" same => n,Set(AGISIGHUP=no)"," same => n,Set(EAGI_AUDIO_FORMAT=slin)",
                      f" same => n,EAGI({peer},{p/'data'/f'{case}-peer'},{p/f'{case}-capture.pcm'},{case})",
                      " same => n,Hangup()"]
        put(p/"etc/extensions.conf","\n".join(local+peers)+"\n")
        self.notices=notices
    def cli(self,command):
        r=S.run([str(BIN),"-C",str(self.conf),"-rx",command],env=ENV,capture_output=True,text=True,timeout=4)
        if r.returncode:raise RuntimeError("Private CLI unavailable")
        return r.stdout
    def launch(self):
        with self.log.open("wb") as f:
            self.proc=S.Popen([str(BIN),"-f","-vv","-C",str(self.conf)],env=ENV,stdin=S.DEVNULL,stdout=f,stderr=S.STDOUT,start_new_session=True)
        def ready():
            if self.proc.poll() is not None:raise RuntimeError("Temporary Asterisk startup failed")
            return (self.p/"run/asterisk.ctl").is_socket()
        wait_for(ready,12)
        mods=self.cli("module show like chan_")
        if re.search(r"\bchan_(pjsip|sip|iax2|dahdi)\.so\b",mods):raise RuntimeError("Unexpected channel driver")
        assert "AudioSocket" in self.cli("core show application AudioSocket")
        self.ami=Ami(self.amiport,self.secret)
        if not self.ami.ping():raise RuntimeError("Read-only AMI ping not verified")
        print("INTEGRATED_PRIVATE_LOCAL_ASTERISK_READY",flush=True)
    def start_case(self,case):
        assert case in {"record","join"}
        self.cli(f"channel originate Local/{case}@gl-media/n extension {case}@gl-peer")
        conn,addr=self.media.accept()
        marker=wait_for(lambda:next((e for e in self.ami.snapshot() if e.get("Event")=="UserEvent"
            and e.get("UserEvent")=="SyntheticReceipt" and e.get("UUID")==str(self.uuids[case])),None),4)
        unique=marker["Uniqueid"];events=self.ami.snapshot()
        modes=("listen",case)
        for mode in modes:
            if marker.get(mode.capitalize())!="1":raise RuntimeError("Missing distinct affirmative Read")
            idx=next(i for i,e in enumerate(events) if e.get("UserEvent")=="Disclosure" and e.get("Kind")==mode
                and e.get("UUID")==str(self.uuids[case]) and e.get("Uniqueid")==unique and e.get("SHA")==self.notices[mode][2])
            endidx=next(i for i in range(idx+1,len(events)) if events[i]==marker or
                (events[i].get("UserEvent")=="Disclosure" and events[i].get("Uniqueid")==unique))
            if not any(e.get("Event")=="DTMFEnd" and e.get("Uniqueid")==unique and e.get("Direction")=="Received" and e.get("Digit")=="1"
                for e in events[idx+1:endidx]):raise RuntimeError("No exact post-disclosure affirmative DTMF event")
        if not any(e.get("Event")=="Newchannel" and e.get("Uniqueid")==unique and re.fullmatch(r"Local/"+case+r"@gl-media-[0-9a-f]+;2",e.get("Channel","")) for e in events):
            raise RuntimeError("Untrusted call identity")
        print("SAME_VOICE_DISCLOSURES_AND_SEPARATE_DTMF_VERIFIED_"+case.upper(),flush=True)
        return conn,unique
    def close(self):
        if self.ami:self.ami.close()
        self.media.close()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(timeout=5)
            except S.TimeoutExpired:self.proc.kill();self.proc.wait(timeout=3)
        print("INTEGRATED_TEMP_ASTERISK_STOPPED",flush=True)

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

def run_case(lab,case,bank,asr,worker,manager,expected_hello):
    sock,unique=lab.start_case(case)
    au=lab.uuids[case]
    guard=AmiPermissionGuard(unique)
    guard.heartbeat(authenticated=lab.ami.ping(),same_channel=True)
    recorder=None
    if case=="record":
        sha=lab.notices["record"][2]
        recorder=ConsentRecorder(au,unique,sha,guard.current)
        assert recorder.event(RecordingWitness(au,unique,"prompt-completed",prompt_sha=sha))
        assert recorder.event(RecordingWitness(au,unique,"DTMFEnd",direction="Received",digit="1"))
    offset=len(lab.ami.snapshot());last_ping=time.monotonic()
    hangup_seen=False;revocation_seen=False
    control_lock=threading.RLock()
    def permission():
        nonlocal offset,last_ping,hangup_seen,revocation_seen
        with control_lock:
            events=lab.ami.snapshot()
            for e in events[offset:]:
                if e.get("Uniqueid")!=unique:continue
                if e.get("Event")=="Hangup":
                    if recorder and not hangup_seen:recorder.event(RecordingWitness(au,unique,"Hangup"))
                    hangup_seen=True
                if e.get("Event") in {"DTMFBegin","DTMFEnd"} and e.get("Direction")=="Received" and e.get("Digit")=="2":
                    if recorder:recorder.revoke()
                    revocation_seen=True
                guard.event(e)
            offset=len(events)
            if not lab.ami.alive:guard.disconnect()
            if time.monotonic()-last_ping>=.25:
                guard.heartbeat(authenticated=lab.ami.ping(),same_channel=not hangup_seen)
                last_ping=time.monotonic()
            return guard.current()
    decisions=[]
    class ObservedAudio(AudioRehearsal):
        def turn(self,pcm):
            d,out=super().turn(pcm);decisions.append((d.intent,d.clip));return d,out
    brain=Rehearsal(bank,lambda _: "unknown")
    bot=BotFrame(ObservedAudio(brain,asr))
    receipt=ConsentReceipt(au,time.monotonic()+15,True,"1",case=="join","1" if case=="join" else "",case=="join")
    sent=0
    def after_send(caller,out):
        nonlocal sent
        sent+=1
        if recorder:recorder.append(caller,out)
    thread=threading.Thread(target=serve_connected,args=(sock,worker,receipt,"rose",bot,permission),
        kwargs={"after_send":after_send},daemon=True)
    thread.start()
    mode="listen" if case=="record" else "join"
    call=wait_for(lambda:next((item for item in manager.exchange("available",{}) if item.get("can_"+mode)),None),3)
    cid=call["call_id"];key=manager.exchange("connect",{"call_id":cid,"manager":"42","mode":mode})["manager_key"]
    captured=bytearray()
    mic=struct.pack("<160h",*(int(7000*math.sin(2*math.pi*733*i/8000)) for i in range(160)))
    begin=time.monotonic()
    try:
        while thread.is_alive() and time.monotonic()-begin<25:
            params={"call_id":cid,"manager":"42","key":key}
            if case=="join":params["mic"]=[base64.b64encode(mic).decode()]*3
            try:result=manager.exchange("exchange",params)
            except Denied:break
            for frame in result["frames"]:captured.extend(base64.b64decode(frame))
            time.sleep(.06)
    finally:
        thread.join(3)
        if thread.is_alive():
            guard.disconnect()
            thread.join(2)
            raise RuntimeError("Media adapter did not end")
        bot.close()
    # Catch the exact final channel event if it arrived after AudioSocket EOF.
    if case=="record":
        wait_for(lambda:any(e.get("Event")=="Hangup" and e.get("Uniqueid")==unique for e in lab.ami.snapshot()),3)
        permission()
    peer=lab.p/f"{case}-capture.pcm"
    wait_for(lambda:peer.is_file() and peer.stat().st_size>0,4)
    peer_pcm=peer.read_bytes()
    peer.unlink()
    if case=="record":
        if not any(clip=="hello" for _,clip in decisions):raise RuntimeError("Real Vosk/guarded answer not verified")
        if not actual_fragment(peer_pcm,expected_hello):raise RuntimeError("Expected Rose reply missing from actual Local peer audio")
        half=b"".join(mix(ZERO,expected_hello[i:i+FRAME].ljust(FRAME,b"\0")) for i in range(0,len(expected_hello),FRAME))
        if not actual_fragment(bytes(captured),half):raise RuntimeError("Manager did not receive expected Rose PCM")
        data=recorder.export_ogg_opus()
        if not data.startswith(b"OggS") or not data or not hangup_seen:raise RuntimeError("Synthetic recording not safely exported in memory after Hangup")
        print("LOCAL_BOTFRAME_VOSK_SAME_VOICE_HELLO_AND_MANAGER_LISTEN_VERIFIED",flush=True)
        print("SYNTHETIC_RECORDING_CONSENT_HANGUP_OPUS_MEMORY_ONLY_BYTES="+str(len(data)),flush=True)
        data=b""
    else:
        if not actual_fragment(peer_pcm,mic*4):raise RuntimeError("Manager PCM did not reach actual Local peer")
        if not revocation_seen:raise RuntimeError("Real AMI DTMF2 withdrawal not observed")
        permission()
        if guard.current():raise RuntimeError("Opt-out guard did not stop")
        try:manager.exchange("exchange",{"call_id":cid,"manager":"42","key":key});raise RuntimeError("Revoked manager lease still active")
        except Denied:pass
        print("LOCAL_MANAGER_JOIN_PCM_AND_REAL_DTMF2_IMMEDIATE_REVOCATION_VERIFIED",flush=True)
    captured.clear();peer_pcm=b""

def main():
    os.umask(0o077)
    assets=Path(os.environ["GL_LAB_ASSETS"])
    manifest=json.loads((assets/"manifest.json").read_text())
    mandatory={k+".wav" for k in BASE}|{"listen_notice.wav","join_notice.wav","record_notice.wav","caller_hello.wav"}
    if not mandatory<=set(manifest):raise RuntimeError("Lab asset manifest incomplete")
    for name in mandatory:
        if not re.fullmatch(r"[a-z_]+\.wav",name) or hashlib.sha256((assets/name).read_bytes()).hexdigest()!=manifest[name]:
            raise RuntimeError("Synthetic lab asset integrity failure")
    bank=SpeechBank({k:assets/(k+".wav") for k in BASE},{k:manifest[k+".wav"] for k in BASE})
    model=Path.home()/".local/share/greenlife-voice-pilot/asr-20261223/vosk-model-small-fa-0.42"
    asr=VoskInput(model)
    with tempfile.TemporaryDirectory(prefix="gl-live-integrated-") as td:
        p=Path(td);lab=Lab(p,assets,manifest)
        relay=Relay(enabled=True)
        wt=secrets_token()+secrets_token();mt=secrets_token()+secrets_token()
        server,handler=server_factory(relay,wt,mt)
        path=str(p/"relay.sock")
        with server(path,handler) as service:
            os.chmod(path,0o600)
            thread=threading.Thread(target=service.serve_forever,daemon=True);thread.start()
            try:
                lab.launch()
                worker=UnixWorker(path,wt);manager=Manager(path,mt)
                run_case(lab,"record",bank,asr,worker,manager,bank.pcm("hello"))
                run_case(lab,"join",bank,asr,worker,manager,bank.pcm("hello"))
                print("INTEGRATED_NO_SIP_NO_EXTERNAL_CALL_NO_PRIVATE_DATA_NO_STAFF_DB_WRITE",flush=True)
            except Exception:
                if lab.log.exists():
                    for line in lab.log.read_text(errors="replace").splitlines()[-20:]:
                        print("LAB_DIAGNOSTIC "+line.replace(lab.secret,"[REDACTED]").replace(str(p),"[SYNTHETIC_TMP]")[:400],flush=True)
                raise
            finally:
                lab.close();service.shutdown();thread.join(2)

if __name__=="__main__":main()
