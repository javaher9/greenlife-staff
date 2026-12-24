"""Owned temporary Asterisk instance + only local channels; no SIP or external dial."""
import base64
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import struct
import subprocess as S
import tempfile
import threading
import time
import uuid

from live_media_relay import Relay
from live_audiosocket_adapter import ConsentReceipt, serve_connected, packet, read_packet

ROOT = Path.home()/".local/greenlife-voip-native-20261222"
BIN = ROOT/"usr/sbin/asterisk"
ARCH = S.check_output(["dpkg-architecture","-qDEB_HOST_MULTIARCH"],text=True).strip()
ENV = dict(os.environ,LD_LIBRARY_PATH=f"{ROOT}/usr/lib/{ARCH}:{ROOT}/lib/{ARCH}:{ROOT}/usr/lib")
MODULE_DIR = next(ROOT.glob("usr/lib/**/app_audiosocket.so")).parent
MODULES = ["pbx_config","res_clioriginate","res_timing_timerfd","res_audiosocket","app_audiosocket",
           "app_echo","app_senddtmf","app_read","app_userevent","format_sln"]
for mod in MODULES:
    if not (MODULE_DIR/(mod+".so")).is_file():
        raise SystemExit("Required synthetic-only module missing: "+mod)

def wait_for(cond,timeout=5):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        result=cond()
        if result:return result
        time.sleep(.02)
    raise RuntimeError("synthetic check timed out")

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return s.getsockname()[1]

def put(path,data):
    path.write_text(data)
    path.chmod(0o600)

class Ami:
    def __init__(self,port,secret):
        self.conn=socket.create_connection(("127.0.0.1",port),timeout=2)
        self.conn.settimeout(.2)
        self.conn.sendall(("Action: Login\r\nUsername: synthetic\r\nSecret: "+secret+"\r\nEvents: on\r\n\r\n").encode())
        self.events=[];self.lock=threading.Lock();self.alive=True;self.login=False;self.buf=b""
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
        wait_for(lambda:self.login)
    def run(self):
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
                            if k in {"Response","Message","Event","Channel","Context","Uniqueid","Direction","Digit","UserEvent","Listen","Join"}:
                                fields[k]=v
                    if fields.get("Response")=="Success":self.login=True
                    if fields.get("Event") in {"Newchannel","DTMFBegin","DTMFEnd","Hangup","UserEvent"}:
                        with self.lock:
                            if len(self.events)<1000:self.events.append(fields)
                            else:self.alive=False
        except OSError:pass
        finally:self.alive=False
    def match(self,**attrs):
        with self.lock:
            return next((e for e in self.events if all(e.get(k)==v for k,v in attrs.items())),None)
    def close(self):
        self.alive=False
        self.conn.close()
        self.thread.join(1)
    def clear(self):
        with self.lock:self.events.clear()

def main():
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="gl-live-synthetic-") as temp, socket.socket() as media:
        p=Path(temp)
        for name in ("etc","run","log","db","var","spool","keys","agi","data"):
            (p/name).mkdir(mode=0o700)
        docs=next(iter(ROOT.glob("usr/share/**/core-en_US.xml")),None)
        if docs is None:
            docs=next(iter((Path.home()/".local/greenlife-sip-service-20261222").glob("**/core-en_US.xml")),None)
        if docs is None or not docs.is_file():raise RuntimeError("packaged Asterisk XML documentation not found")
        target=p/"data/documentation"
        target.mkdir(mode=0o700)
        for source in docs.parent.glob("*.xml"):
            if source.is_file():shutil.copy2(source,target/source.name)
        if not (target/"core-en_US.xml").is_file():raise RuntimeError("synthetic documentation copy incomplete")
        put(p/"etc/stasis.conf","[threadpool]\ninitial_size=1\nmax_size=5\n[declined_message_types]\n")
        media.bind(("127.0.0.1",0));media.listen(3);media.settimeout(5)
        port=media.getsockname()[1];amiport=free_port()
        echo_uuid=uuid.uuid4();stop_uuid=uuid.uuid4();secret=secrets.token_urlsafe(32)
        parallel_ids=[uuid.uuid4() for _ in range(3)]
        parallel_routes="".join(f"exten => multi{i},1,Answer()\n same => n,AudioSocket({u},127.0.0.1:{port})\n same => n,Hangup()\n" for i,u in enumerate(parallel_ids))
        parallel_peers="".join(f"exten => multi{i},1,Answer()\n same => n,Echo()\n same => n,Hangup()\n" for i in range(3))
        conf=p/"etc/asterisk.conf"
        put(conf,"[directories]\n"+"\n".join(f"{k} => {v}" for k,v in {
            "astetcdir":p/"etc","astmoddir":MODULE_DIR,"astvarlibdir":p/"var",
            "astdbdir":p/"db","astkeydir":p/"keys","astdatadir":p/"data",
            "astagidir":p/"agi","astspooldir":p/"spool","astrundir":p/"run",
            "astlogdir":p/"log","astsbindir":BIN.parent}.items())+
            "\n[options]\nnofork=yes\nverbose=0\ndebug=0\n[files]\nastctl=asterisk.ctl\nastctlpermissions=0600\n")
        put(p/"etc/modules.conf","[modules]\nautoload=no\n"+"\n".join("load => "+m+".so" for m in MODULES)+"\n")
        put(p/"etc/logger.conf","[general]\n[logfiles]\nconsole => warning,error\n")
        put(p/"etc/manager.conf",f"[general]\nenabled=yes\nwebenabled=no\nport={amiport}\nbindaddr=127.0.0.1\ndisplayconnects=no\n[synthetic]\nsecret={secret}\nread=system,call,dtmf,user\nwrite=none\ndeny=0.0.0.0/0.0.0.0\npermit=127.0.0.1/255.255.255.255\n")
        dollar=chr(36)
        put(p/"etc/extensions.conf",f"""[general]
static=yes
writeprotect=yes
[gl-media]
exten => echo,1,Answer()
 same => n,AudioSocket({echo_uuid},127.0.0.1:{port})
 same => n,Hangup()
exten => stop,1,Answer()
 same => n,AudioSocket({stop_uuid},127.0.0.1:{port})
 same => n,Hangup()
exten => consent,1,Answer()
 same => n,Read(LISTEN,,1,,1,2)
 same => n,Read(JOIN,,1,,1,2)
 same => n,UserEvent(SyntheticConsent,Listen: {dollar}{{LISTEN}},Join: {dollar}{{JOIN}})
 same => n,Hangup()
{parallel_routes}[gl-peer]
{parallel_peers}exten => echo,1,Answer()
 same => n,Echo()
 same => n,Hangup()
exten => stop,1,Answer()
 same => n,Wait(0.3)
 same => n,SendDTMF(2)
 same => n,Wait(0.7)
 same => n,Hangup()
exten => consent,1,Answer()
 same => n,Wait(0.3)
 same => n,SendDTMF(1)
 same => n,Wait(0.3)
 same => n,SendDTMF(1)
 same => n,Wait(0.5)
 same => n,Hangup()
""")
        log=p/"asterisk-launch.log"
        proc=None;ami=None
        def cli(cmd):
            procres=S.run([str(BIN),"-C",str(conf),"-rx",cmd],env=ENV,capture_output=True,text=True,timeout=4)
            if procres.returncode:raise RuntimeError("isolated CLI unavailable")
            return procres.stdout
        def originate(which):
            if which not in {"echo","stop","consent","multi0","multi1","multi2"}:raise ValueError()
            # Hard-coded Local channels only; no SIP drivers, trunks, phone numbers or external route.
            res=cli(f"channel originate Local/{which}@gl-media/n extension {which}@gl-peer")
            if "No such" in res:raise RuntimeError("local originate unavailable")
        try:
            with log.open("wb") as logfile:
                proc=S.Popen([str(BIN),"-f","-vv","-C",str(conf)],env=ENV,stdin=S.DEVNULL,stdout=logfile,stderr=S.STDOUT,start_new_session=True)
            def socket_ready():
                if proc.poll() is not None:raise RuntimeError("temporary Asterisk exited rc="+str(proc.returncode))
                return (p/"run/asterisk.ctl").is_socket()
            wait_for(socket_ready,12)
            wait_for(lambda:"Asterisk" in cli("core show version"),5)
            mods=cli("module show like chan_")
            if re.search(r"\bchan_(pjsip|sip|iax2|dahdi)\.so\b",mods):
                raise RuntimeError("unexpected channel modules; refuse any test")
            assert "AudioSocket" in cli("core show application AudioSocket")
            print("TEMP_ASTERISK_ISOLATED_LOCAL_ONLY",flush=True)
            ami=Ami(amiport,secret)
            # First verify two distinct DTMF collection steps on an isolated
            # synthetic local call. No actual prompts here, just mechanism.
            originate("consent")
            consent=wait_for(lambda:ami.match(Event="UserEvent",UserEvent="SyntheticConsent"),5)
            if consent.get("Listen")!="1" or consent.get("Join")!="1":
                raise RuntimeError("two separate Read consent values not verified")
            print("LOCAL_DUAL_DTMF_READ_VERIFIED",flush=True)
            ami.clear()
            # Echo local channel verifies real AudioSocket outbound and inbound PCM.
            originate("echo")
            conn,addr=media.accept()
            with conn:
                conn.settimeout(.5)
                kind,payload=read_packet(conn)
                if kind!=1 or payload!=echo_uuid.bytes:raise RuntimeError("unexpected UUID")
                tone=struct.pack("<160h",*(int(9000*math.sin(2*math.pi*440*i/8000)) for i in range(160)))
                time.sleep(.2)
                for _ in range(10):
                    conn.sendall(packet(0x10,tone))
                    time.sleep(.02)
                echoed=False
                for _ in range(20):
                    try:kind,data=read_packet(conn)
                    except socket.timeout:break
                    if kind==0x10 and tone in data:echoed=True;break
                if not echoed:raise RuntimeError("PCM echo not verified")
                conn.sendall(packet(0))
            print("REAL_AUDIOSOCKET_TWO_WAY_PCM_ECHO_VERIFIED",flush=True)
            time.sleep(.3)
            ami.clear()
            # Exact-version AudioSocket ignores DTMF as media; AMI event is
            # observed only in this isolated synthetic process and matched to
            # its exact local channel Uniqueid, not any production channel.
            originate("stop")
            conn,addr=media.accept()
            with conn:
                conn.settimeout(.5)
                kind,payload=read_packet(conn)
                if kind!=1 or payload!=stop_uuid.bytes:raise RuntimeError("unexpected stop UUID")
                event=wait_for(lambda:next((e for e in ami.events if e.get("Event")=="DTMFEnd"
                    and e.get("Direction")=="Received" and e.get("Digit")=="2"
                    and re.fullmatch(r"Local/stop@gl-media-[0-9a-f]+;2",e.get("Channel",""))),None),3)
                associated=ami.match(Event="Newchannel",Channel=event["Channel"],Uniqueid=event["Uniqueid"])
                if not associated:raise RuntimeError("opt-out channel identity unverified")
                # End the synthetic stream immediately on exact-channel opt-out.
                conn.sendall(packet(0))
            print("REAL_LOCAL_AMI_DTMF_OPTOUT_MATCHED_AND_STREAM_CLOSED",flush=True)

            # Three real Local Asterisk AudioSocket legs; no trunk driver is loaded.
            time.sleep(.4)
            for i in range(3):originate("multi"+str(i))
            sockets={}
            try:
                for _ in range(3):
                    conn,_=media.accept();conn.settimeout(.6)
                    kind,payload=read_packet(conn)
                    if kind!=1 or payload not in [u.bytes for u in parallel_ids] or payload in sockets:
                        conn.close();raise RuntimeError("unexpected or duplicate UUID")
                    sockets[payload]=conn
                assert len(sockets)==3
                tones=[struct.pack("<160h",*(int(9000*math.sin(2*math.pi*f*i/8000)) for i in range(160))) for f in (350,600,950)]
                barrier=threading.Barrier(3)
                from concurrent.futures import ThreadPoolExecutor
                from staff_rehearsal import StaffTest
                class MockBank:
                    def available(self,k):return True
                brains=[StaffTest(MockBank(),lambda _: "unknown",training_review=True) for _ in range(3)]
                def echo_leg(i,barrier=None):
                    sock=sockets[parallel_ids[i].bytes]
                    if barrier:barrier.wait(4)
                    for _ in range(12):
                        sock.sendall(packet(0x10,tones[i]))
                        time.sleep(.02)
                    deadline=time.monotonic()+3
                    own=False
                    while time.monotonic()<deadline:
                        try:kind,raw=read_packet(sock)
                        except socket.timeout:continue
                        if kind==0x10:
                            if any(t in raw for j,t in enumerate(tones) if j!=i):raise RuntimeError("cross-talk")
                            if tones[i] in raw:own=True;break
                    if not own:raise RuntimeError("own audio not echoed")
                    return own
                def lane(i):
                    echo_leg(i,barrier)
                    brain=brains[i]
                    if i==0:
                        assert brain.respond("بله",.99).clip=="test_offer"
                        assert brain.respond("بله",.99).clip=="test_confirm" and brain.test_confirmed
                    elif i==1:
                        assert brain.respond("نه",.99).ended and not brain.permission
                    else:
                        for _ in range(2):brain.respond("",0)
                        assert not brain.permission and not brain.test_confirmed
                        assert brain.respond("بله",.99).clip=="test_offer"
                        assert not brain.test_confirmed
                with ThreadPoolExecutor(max_workers=3) as e:
                    list(e.map(lane,range(3)))
                assert len({id(b) for b in brains})==3 and brains[0].test_confirmed and brains[1].ended and not brains[2].test_confirmed
                optout=sockets.pop(parallel_ids[1].bytes);optout.sendall(packet(0));optout.close()
                with ThreadPoolExecutor(max_workers=2) as e:
                    assert all(e.map(echo_leg,(0,2)))
                print("THREE_CONCURRENT_LOCAL_AUDIOSOCKET_LEGS_DISTINCT_UUID_NO_CROSSTALK",flush=True)
                print("THREE_STATE_ISOLATION_MOCK_CONFIRM_DECLINE_SILENCE_PASS",flush=True)
                print("ONE_LOCAL_LEG_HANGUP_OTHER_TWO_CONTINUE",flush=True)
            finally:
                for sock in sockets.values():
                    try:sock.sendall(packet(0))
                    except OSError:pass
                    sock.close()

            print("NO_SIP_NO_EXTERNAL_CALL_NO_PRODUCTION_SERVICE_CHANGE",flush=True)
        except Exception:
            if log.exists():
                lines=log.read_text(errors="replace").splitlines()[-35:]
                for entry in lines:
                    entry=entry.replace(secret,"[REDACTED]").replace(str(p),"[SYNTHETIC_TMP]").replace(str(echo_uuid),"[LOCAL_UUID]").replace(str(stop_uuid),"[LOCAL_UUID]")
                    print("SYNTHETIC_STARTUP_LOG "+entry[:600],flush=True)
            raise
        finally:
            if ami:ami.close()
            if proc and proc.poll() is None:
                proc.terminate()
                try:proc.wait(timeout=5)
                except S.TimeoutExpired:proc.kill();proc.wait(timeout=3)
            if proc and proc.poll() is None:raise RuntimeError("synthetic process did not terminate")
            print("TEMP_ASTERISK_STOPPED",flush=True)

if __name__=="__main__":main()
