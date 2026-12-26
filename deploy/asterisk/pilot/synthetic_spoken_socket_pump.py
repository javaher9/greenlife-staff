"""Synthetic Local AudioSocket fixture: preserve frame boundaries and discard pre-consent speech.
No dialer, service changes, public listener, or real caller data.
"""
import collections, socket, struct, threading, time
from live_audiosocket_adapter import packet,read_packet
from live_media_relay import Denied
FRAME=320
ZERO=bytes(FRAME)

def voiced(frame):
    return sum(abs(x) for x in struct.unpack("<160h",frame))/160>=275

class Pump:
    def __init__(self,sock,expected):
        self.sock=sock;self.sock.settimeout(.3)
        kind,data=read_packet(sock)
        if kind!=1 or data!=expected:raise Denied("wrong synthetic call")
        self.identity=data;self.buffer=b"";self.queue=collections.deque()
        self.cv=threading.Condition();self.stop_flag=False;self.closed=False;self.failed=False
        self.discard=True;self.overlap=False
        self.thread=threading.Thread(target=self.loop,daemon=True);self.thread.start()
    def loop(self):
        try:
            while not self.stop_flag:
                try:part=self.sock.recv(4096)
                except socket.timeout:continue
                if not part:break
                self.buffer+=part
                while len(self.buffer)>=3:
                    kind,size=struct.unpack("!BH",self.buffer[:3])
                    if not((kind==0 and size==0) or (kind==16 and 0<size<=3840 and size%FRAME==0)):
                        raise Denied("unexpected AudioSocket frame")
                    if len(self.buffer)<3+size:break
                    data=self.buffer[3:3+size];self.buffer=self.buffer[3+size:]
                    with self.cv:
                        if kind==0:self.closed=True;self.cv.notify_all();return
                        for off in range(0,len(data),FRAME):
                            frame=data[off:off+FRAME]
                            if self.discard:
                                if voiced(frame):self.overlap=True
                            else:
                                if len(self.queue)>=150:raise Denied("audio queue overflow")
                                self.queue.append((time.monotonic(),frame))
                        self.cv.notify_all()
        except Exception:
            with self.cv:self.failed=True;self.cv.notify_all()
        finally:
            with self.cv:self.closed=True;self.cv.notify_all()
    def begin(self):
        with self.cv:self.queue.clear();self.discard=True;self.overlap=False
    def end(self):
        with self.cv:
            self.queue.clear();self.discard=False
            return time.monotonic(),self.overlap
    def next(self,timeout=.5):
        end=time.monotonic()+timeout
        with self.cv:
            while not self.queue:
                if self.closed or self.failed:raise EOFError()
                left=end-time.monotonic()
                if left<=0:raise socket.timeout()
                self.cv.wait(left)
            if self.failed:raise Denied("media unavailable")
            return self.queue.popleft()
    def send(self,frame):
        assert type(frame) is bytes and len(frame)==FRAME
        self.sock.sendall(packet(16,frame))
    def close(self):
        self.stop_flag=True
        try:self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:pass
        self.sock.close()
        self.thread.join(.5)

class AdapterSocket:
    """Only the already verified UUID plus new frames, never consent audio."""
    def __init__(self,pump):
        self.pump=pump;self.prefix=packet(1,pump.identity);self.timeout=.4
        with pump.cv:pump.queue.clear()
    def settimeout(self,timeout):self.timeout=timeout
    def recv(self,n):
        if not self.prefix:
            try:_,data=self.pump.next(self.timeout)
            except EOFError:return b""
            self.prefix=packet(16,data)
        out=self.prefix[:n];self.prefix=self.prefix[n:]
        return out
    def sendall(self,data):self.pump.sock.sendall(data)
    def shutdown(self,how):
        try:self.pump.sock.shutdown(how)
        except OSError:pass
    def close(self):self.pump.close()

def play_complete(pump,pcm):
    pump.begin()
    padded=pcm.ljust((len(pcm)+FRAME-1)//FRAME*FRAME,b"\0")
    start=time.monotonic()
    for off in range(0,len(padded),FRAME):
        goal=start+(off//FRAME)*.02
        if time.monotonic()<goal:time.sleep(goal-time.monotonic())
        pump.send(padded[off:off+FRAME])
    goal=start+(len(padded)//FRAME)*.02
    if time.monotonic()<goal:time.sleep(goal-time.monotonic())
    return pump.end()

def collect_single(pump,started):
    """First bounded post-prompt speech turn; early/overlapping voices deny."""
    data=bytearray();had=False;quiet=0;early=False;first=None;last=None
    limit=started+4
    while time.monotonic()<limit:
        try:stamp,frame=pump.next(min(.4,max(.01,limit-time.monotonic())))
        except socket.timeout:
            if had:break
            continue
        if stamp<started:continue
        if stamp<started+.15:
            if voiced(frame):early=True
            continue
        if voiced(frame):
            if not had:first=stamp
            had=True;quiet=0;last=stamp+.02
        elif had:quiet+=1
        if had:data.extend(frame)
        if quiet>=20 or len(data)>=FRAME*150:break
    return bytes(data),bool(had and not early),first,last

def send_pcm(sock,pcm):
    pcm=pcm.ljust((len(pcm)+FRAME-1)//FRAME*FRAME,b"\0")
    start=time.monotonic()
    for off in range(0,len(pcm),FRAME):
        goal=start+off/16000
        if time.monotonic()<goal:time.sleep(goal-time.monotonic())
        sock.sendall(packet(16,pcm[off:off+FRAME]))

def receive_notice(sock,expected):
    padded=expected.ljust((len(expected)+FRAME-1)//FRAME*FRAME,b"\0")
    data=bytearray();deadline=time.monotonic()+len(padded)/16000+3
    sock.settimeout(.5)
    while time.monotonic()<deadline:
        try:kind,block=read_packet(sock)
        except socket.timeout:continue
        if kind!=16:raise Denied("unexpected notice media")
        data.extend(block)
        if padded in data:return
        if len(data)>len(padded)+16000:break
    raise Denied("actual synthetic peer did not receive exact voice notice")
