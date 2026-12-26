"""Read-only local synthetic lab helpers; no user audio persistence."""
import json, socket, struct, threading, time, uuid, wave
from test_local_asterisk_lab import wait_for
from live_audiosocket_adapter import UnixWorkerConnection
from live_media_relay import Denied
RATE=8000
FRAME=320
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

