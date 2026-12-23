"""Asterisk 22.2 AudioSocket media adapter (isolated pilot only).

No listener, dialplan, or call origination is created by this module. The
one-shot trusted call controller must pass an already connected socket, a
single-use consent receipt from the same call's explicit pre-media prompts,
and a validated continuous permission callback. Asterisk 22.2's AudioSocket
application forwards voice, not DTMF; do not claim to decode its nonexistent
DTMF packets. Real deployment is blocked on a tested withdrawal mechanism.
"""
import base64
import hmac
import http.client
import json
import os
import socket
import struct
import threading
import time
import uuid
from dataclasses import dataclass,field
from collections import deque

from live_media_relay import Denied, FRAME_BYTES, FRAME_LIMIT

SILENCE = bytes(FRAME_BYTES)
PILOT_LIMIT=180


@dataclass
class ConsentReceipt:
    """Trusted runtime memory only. Never instantiate from a browser request."""
    call_uuid: uuid.UUID
    expires: float
    listen_disclosed: bool
    listen_digit: str
    join_disclosed: bool=False
    join_digit: str=""
    join_announced: bool=False
    _used: bool=field(default=False,init=False,repr=False)
    _lock: object=field(default_factory=threading.Lock,init=False,repr=False)

    def consume(self, match, now):
        with self._lock:
            if (self._used or not isinstance(self.call_uuid,uuid.UUID)
                    or not isinstance(match,bytes)
                    or not hmac.compare_digest(match,self.call_uuid.bytes)
                    or now>=self.expires or not self.listen_disclosed is True
                    or self.listen_digit!="1"):
                raise Denied("call or consent unavailable")
            self._used=True
            return bool(self.join_disclosed is True and self.join_announced is True
                        and self.join_digit=="1")


def read_exact(sock,n):
    data=bytearray()
    while len(data)<n:
        part=sock.recv(n-len(data))
        if not part:
            raise EOFError()
        data.extend(part)
    return bytes(data)


def read_packet(sock):
    kind,size=struct.unpack("!BH",read_exact(sock,3))
    if ((kind==0 and size==0) or (kind==1 and size==16)
            or (kind==0x10 and 0<size<=FRAME_BYTES*FRAME_LIMIT and size%FRAME_BYTES==0)):
        return kind,read_exact(sock,size)
    raise Denied("unexpected media packet")


def packet(kind,data=b""):
    return struct.pack("!BH",kind,len(data))+data


def mix(left,right):
    if len(left)!=FRAME_BYTES or len(right)!=FRAME_BYTES:
        raise Denied("invalid audio")
    # Divide the two signed PCM values by two to avoid clipping.
    a=struct.unpack("<160h",left);b=struct.unpack("<160h",right)
    return struct.pack("<160h",*((x+y)//2 for x,y in zip(a,b)))


def unpack_manager_frames(result):
    if not isinstance(result,dict) or type(result.get("joined")) is not bool:
        raise Denied("invalid relay response")
    items=result.get("frames")
    if not isinstance(items,list) or len(items)>FRAME_LIMIT:
        raise Denied("invalid relay response")
    frames=[]
    for item in items:
        if not isinstance(item,str) or len(item)!=428:
            raise Denied("invalid relay response")
        data=base64.b64decode(item,validate=True)
        if len(data)!=FRAME_BYTES:
            raise Denied("invalid relay response")
        frames.append(data)
    if frames and not result["joined"]:
        raise Denied("unsolicited microphone data")
    generation=result.get("generation")
    if type(generation) is not int or ((generation>0)!=result["joined"]):
        raise Denied("invalid relay response")
    return result["joined"],generation,frames


class UnixWorkerConnection(http.client.HTTPConnection):
    def __init__(self,path):
        super().__init__("localhost",timeout=.15)
        self.path=path

    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class UnixWorker:
    """Private runtime-side role, never accessible to Staff users."""
    def __init__(self,path,token):
        if (not os.path.isabs(path) or not isinstance(token,str) or len(token)<32):
            raise Denied("worker configuration unavailable")
        self.path=path
        self.token=token
    def _send(self,action,params):
        connection=UnixWorkerConnection(self.path)
        try:
            body=json.dumps({"action":action,"params":params},separators=(",",":"))
            connection.request("POST","/exchange",body=body,
                headers={"Authorization":"Bearer "+self.token,"Content-Type":"application/json"})
            res=connection.getresponse()
            data=res.read(8193)
            if res.status!=200 or len(data)>8192:
                raise Denied("relay unavailable")
            payload=json.loads(data)
            if not isinstance(payload,dict) or payload.get("ok") is not True:
                raise Denied("relay unavailable")
            return payload["result"]
        finally:connection.close()
    def open_call(self,assistant):
        return self._send("open",{"assistant":assistant})
    def consent(self,call_id,lease,mode,granted,disclosure,announcement=False):
        return self._send("consent",dict(call_id=call_id,lease=lease,mode=mode,
            granted=granted,disclosure=disclosure,announcement=announcement))
    def worker_exchange(self,call_id,lease,incoming):
        return self._send("exchange",dict(call_id=call_id,lease=lease,incoming=incoming))
    def end(self,call_id,lease):
        return self._send("end",dict(call_id=call_id,lease=lease))


def serve_connected(sock,worker,receipt,assistant,bot_frame,permission_current,
                    *,now=time.monotonic,pause=time.sleep,after_send=None):
    """Bridge one explicitly authorized, already answered pilot call.

    bot_frame(inbound) produces one 20 ms PCM frame from the assistant engine.
    permission_current() must be a verified *continuous* signal (not a constant
    or a stale cached approval). False, ambiguity, exception, disconnect and
    timeout terminate relay access. This function never dials or binds a port.
    """
    call=None;lease=None
    mic=deque(maxlen=FRAME_LIMIT)
    previous=SILENCE
    last_generation=0
    sock.settimeout(.4)
    deadline=now()+PILOT_LIMIT
    try:
        if not callable(bot_frame) or not callable(permission_current) or permission_current() is not True:
            raise Denied("continuous permission unavailable")
        kind,identity=read_packet(sock)
        if kind!=1:
            raise Denied("matching call UUID required")
        may_join=receipt.consume(identity,now())
        res=worker.open_call(assistant)
        call,lease=res["call_id"],res["worker_lease"]
        worker.consent(call,lease,"listen",True,"listen-v1")
        if may_join:
            worker.consent(call,lease,"join",True,"join-v1",True)
        next_frame=now()
        while now()<deadline:
            if permission_current() is not True:
                raise Denied("permission withdrawn")
            kind,data=read_packet(sock)
            if kind==0:
                return
            if kind!=0x10:
                raise Denied("unexpected packet")
            for offset in range(0,len(data),FRAME_BYTES):
                if permission_current() is not True or now()>=deadline:
                    raise Denied("permission withdrawn or expired")
                incoming=data[offset:offset+FRAME_BYTES]
                # Listener gets the caller plus the previously sent frame.
                # No microphone loopback into the remote caller beyond actual
                # one-way injection, as the media mix is only returned to Staff.
                feed=base64.b64encode(mix(incoming,previous)).decode()
                result=worker.worker_exchange(call,lease,[feed])
                joined,generation,frames=unpack_manager_frames(result)
                if generation!=last_generation:
                    mic.clear()
                    last_generation=generation
                if permission_current() is not True:
                    raise Denied("permission withdrawn")
                if joined:
                    if not may_join:
                        raise Denied("joining not authorized")
                    mic.extend((now(),f) for f in frames)
                    while mic and now()-mic[0][0]>.24:
                        mic.popleft()
                    outgoing=mic.popleft()[1] if mic else SILENCE
                else:
                    mic.clear()
                    outgoing=bot_frame(incoming)
                    if not isinstance(outgoing,bytes) or len(outgoing)!=FRAME_BYTES:
                        raise Denied("invalid assistant PCM")
                if now()<next_frame:
                    pause(next_frame-now())
                if permission_current() is not True or now()>=deadline:
                    raise Denied("permission withdrawn or expired")
                sock.sendall(packet(0x10,outgoing))
                if after_send is not None:
                    # Only successfully transmitted frames, never predicted or failed audio.
                    after_send(incoming,outgoing)
                previous=outgoing
                next_frame=max(next_frame+.02,now())
    except Exception:
        # No exceptions, audio, identifiers or credentials are logged here.
        return
    finally:
        mic.clear()
        previous=SILENCE
        if call and lease:
            try:worker.end(call,lease)
            except Exception:pass
        try:sock.shutdown(socket.SHUT_RDWR)
        except OSError:pass
        sock.close()
