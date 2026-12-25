"""Non-blocking 20ms PCM bridge and memory-only recording consent pilot.
No socket listener, no call originator, no files, no recording by default.
"""
from __future__ import annotations
import concurrent.futures, io, struct, wave, uuid, re, threading, subprocess, sys, time, math
from array import array
from collections import deque
from dataclasses import dataclass
from typing import Callable
from rose_advanced import AudioRehearsal, Decision

FRAME=320
ZERO=b"\0"*FRAME
MAX_UTTERANCE=192000  # 12 seconds, caller-only 8 kHz PCM
PRE_ROLL_FRAMES=5  # recover quiet onset before the VAD threshold
DEFERRED_GAP=ZERO*10  # short separator between already separated turns
INFERENCE_DEADLINE_SECONDS=10.0  # includes ASR, classifier and reply selection
def _frames(pcm):
    return deque(pcm[i:i+FRAME].ljust(FRAME,b"\0") for i in range(0,len(pcm),FRAME))
def _voiced(pcm):
    return sum(abs(x) for x in struct.unpack("<160h",pcm))/160>=275
def upsample(pcm):
    # Asterisk supplies 8k s16le; linear interpolation to Vosk's 16k.
    if len(pcm)%2:raise struct.error("incomplete s16le PCM sample")
    a=array("h");a.frombytes(pcm)
    if sys.byteorder!="little":a.byteswap()
    if not a:return b""
    # Strided arrays preserve the exact old integer-interpolation samples,
    # without per-sample min()/tuple extension or giant pack argument lists.
    b=array("h",[0])*(2*len(a));b[::2]=a
    b[1::2]=array("h",((x+y)//2 for x,y in zip(a,a[1:])))+array("h",[a[-1]])
    if sys.byteorder!="little":b.byteswap()
    return b.tobytes()

class BotFrame:
    """Callable accepted by the separate AudioSocket adapter (8k, 20 ms frames).
    Model/ASR runs in a bounded background worker; callback never waits for them.
    An interrupted pending answer is discarded, rather than stacking speech.
    A separate call controller must stop on closing_ready, including explicit optout.
    """
    def __init__(self, audio:AudioRehearsal, *, inference_timeout=INFERENCE_DEADLINE_SECONDS, clock=time.monotonic):
        if (type(inference_timeout) not in {int,float} or not math.isfinite(inference_timeout)
            or not 0.1<=inference_timeout<=12 or not callable(clock)):
            raise ValueError("invalid bounded inference deadline")
        self.audio=audio
        self.inference_timeout=float(inference_timeout)
        self.clock=clock
        self.pending_deadline=None
        self.close_reason=None
        self.worker=concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.pending=None
        self.out=_frames(audio.brain.bank.pcm(audio.brain.opening().clip))
        self.incoming=bytearray()
        self.pre_roll=deque(maxlen=PRE_ROLL_FRAMES)
        self.voiced=0;self.quiet=0;self.idle=0
        self.interrupted=False
        self.deferred=None
        self.closed=False
    def _turn_caller8k(self,pcm:bytes):
        # Avoid even CPU-bound resampling on the real-time 20 ms callback.
        # Ordered per-call worker still receives exactly the same samples.
        return self.audio.turn(upsample(pcm))
    def _submit(self,func,pcm):
        self.pending_deadline=self.clock()+self.inference_timeout
        try:self.pending=self.worker.submit(func,pcm)
        except Exception:self._abort("inference_error")
    def _abort(self,reason):
        # This is a transport-safe closure, not an inferred opt-out, recording
        # grant, or automatically authorized human transfer. A late future may
        # still run; it is detached and can never emit PCM or drive a next turn.
        if self.close_reason is None:self.close_reason=reason
        self.closed=True
        self.out.clear();self.incoming.clear();self.pre_roll.clear();self.deferred=None
        self.voiced=0;self.quiet=0;self.idle=0;self.interrupted=False
        pending=self.pending
        self.pending=None;self.pending_deadline=None
        if pending is not None:pending.cancel()
    def _expire_pending(self):
        if (not self.closed and self.pending is not None and self.pending_deadline is not None
            and self.clock()>=self.pending_deadline):
            self._abort("inference_timeout")
    def __call__(self,frame:bytes)->bytes:
        self._expire_pending()
        if self.closed or len(frame)!=FRAME: return ZERO
        if self.pending and self.pending.done():
            try:
                decision,reply=self.pending.result()
                if not self.interrupted or decision.ended:
                    self.out=_frames(reply)
                if decision.ended: self.deferred=None
            except Exception:
                # Unexpected inference errors cannot generate arbitrary replies.
                self._abort("inference_error")
            finally:
                self.pending=None;self.pending_deadline=None;self.interrupted=False
            if self.deferred is not None and not self.closed and not self.audio.brain.ended:
                self.out.clear()
                captured=self.deferred;self.deferred=None
                self._submit(self._turn_caller8k,captured)
        if self.closed: return ZERO
        if self.audio.brain.ended:
            return self.out.popleft() if self.out else ZERO
        spoken=_voiced(frame)
        if spoken:
            if not self.voiced:
                self.incoming.extend(b"".join(self.pre_roll))
                self.pre_roll.clear()
            self.voiced+=1;self.quiet=0
            if self.voiced>=3:
                self.out.clear()
                if self.pending: self.interrupted=True
        elif self.voiced:
            self.quiet+=1
        else:
            self.pre_roll.append(frame)
        if self.voiced:
            self.incoming.extend(frame)
            if len(self.incoming)>=MAX_UTTERANCE or self.quiet>=20: # <=12 seconds, 400ms endpoint
                captured=bytes(self.incoming[:MAX_UTTERANCE])
                if len(captured)>=FRAME*6 and self.voiced>=3 and self.pending is None:
                    self._submit(self._turn_caller8k,captured)
                # Keep the interrupted speech, including a second safety request,
                # inside a single bounded caller-only buffer instead of ending a
                # normal call merely because two quick turns arrived during ASR.
                elif self.pending is not None and self.voiced>=3:
                    self.interrupted=True
                    if self.deferred is None:
                        self.deferred=captured
                    elif len(self.deferred)+len(DEFERRED_GAP)+len(captured)<=MAX_UTTERANCE:
                        self.deferred+=DEFERRED_GAP+captured
                    else:
                        # A genuine bounded-buffer overrun must not silently lose
                        # a possible opt-out. Terminate safely, never keep selling.
                        self._abort("buffer_overflow")
                self.incoming.clear();self.pre_roll.clear();self.voiced=0;self.quiet=0
        # Bounded silence timeout only while neither speaking nor awaiting inference.
        if not self.out and not self.pending and not self.voiced and not spoken:
            self.idle+=1
            if self.idle>=125:
                self.idle=0
                self._submit(self.audio.turn,b"")
        else:self.idle=0
        return self.out.popleft() if self.out else ZERO
    @property
    def closing_ready(self):
        self._expire_pending()
        return self.closed or (self.audio.brain.ended and self.pending is None and not self.out)
    def close(self):
        self._abort("controller_closed")
        self.worker.shutdown(wait=False,cancel_futures=True)

@dataclass(frozen=True)
class RecordingWitness:
    """From trusted telephony control, not from HTTP/browser or utterance text."""
    call_id:uuid.UUID
    uniqueid:str
    event:str
    direction:str=""
    digit:str=""
    prompt_sha:str=""

class ConsentRecorder:
    """One memory-only, consent-gated recording rehearsal. No filesystem or sharing.
    Input/output blocks must be synchronized 8k PCM frames. Controller must feed
    verified events from the exact channel and separate fully played disclosure.
    """
    def __init__(self,call_id:uuid.UUID,uniqueid:str,prompt_sha:str,continuous_permission:Callable[[],bool],max_seconds=120,*,consent_mode="spoken"):
        if (not isinstance(call_id,uuid.UUID) or not uniqueid or not re.fullmatch(r"[a-f0-9]{64}",prompt_sha)
            or not callable(continuous_permission) or not 1<=max_seconds<=180
            or consent_mode not in {"spoken","dtmf_fixture"}):
            raise ValueError("invalid consent binding")
        self.call_id=call_id;self.uniqueid=uniqueid;self.prompt_sha=prompt_sha
        self.continuous=continuous_permission;self.max_bytes=8000*2*max_seconds
        self.consent_mode=consent_mode
        self.disclosed=False;self.granted=False;self.revoked=False;self.finished=False
        self.data=bytearray(); self.lock=threading.RLock()
    def _valid(self,evt):
        return (isinstance(evt,RecordingWitness) and evt.call_id==self.call_id and evt.uniqueid==self.uniqueid)
    def _allowed(self):
        try: return self.continuous() is True
        except Exception:return False
    def revoke(self):
        with self.lock:
            self.revoked=True;self.granted=False
            # Discard previous content on withdrawal, not merely subsequent frames.
            self.data.clear()
    def event(self,evt:RecordingWitness):
        with self.lock:return self._event(evt)
    def _event(self,evt):
        if not self._valid(evt) or self.finished or self.revoked:return False
        if not self._allowed():
            self.revoke();return False
        if evt.event=="prompt-completed" and evt.prompt_sha==self.prompt_sha and not self.granted:
            self.disclosed=True;return True
        if evt.event=="DTMFEnd" and evt.direction=="Received":
            if evt.digit=="2":
                self.revoke();return True
            if evt.digit=="1" and self.disclosed and self.consent_mode=="dtmf_fixture":
                self.granted=True;return True
        if evt.event=="Hangup":
            self.finished=True;return True
        return False
    def grant_spoken(self,receipt,now:float)->bool:
        from spoken_consent import SpokenModeReceipt
        with self.lock:
            if (self.consent_mode!="spoken" or self.finished or self.revoked or self.granted
                or not self.disclosed or not self._allowed() or not isinstance(receipt,SpokenModeReceipt)):
                return False
            if not receipt.consume(self.call_id.bytes,now,purpose="record",uniqueid=self.uniqueid,prompt_sha=self.prompt_sha):
                return False
            self.granted=True
            return True
    def append(self,caller_pcm:bytes,bot_pcm:bytes):
        with self.lock:return self._append(caller_pcm,bot_pcm)
    def _append(self,caller_pcm,bot_pcm):
        if self.revoked or self.finished or not self.granted: return False
        if not self._allowed() or len(caller_pcm)!=FRAME or len(bot_pcm)!=FRAME or len(self.data)+FRAME>self.max_bytes:
            self.revoke();return False
        a=struct.unpack("<160h",caller_pcm);b=struct.unpack("<160h",bot_pcm)
        self.data.extend(struct.pack("<160h",*((x+y)//2 for x,y in zip(a,b))))
        return True
    def export_wav(self)->bytes:
        with self.lock:return self._export_wav()
    def _export_wav(self):
        # Export only after trusted end; no output if missing, revoked or any guard failed.
        if not self.finished or not self.granted or self.revoked or not self.data:
            return b""
        out=io.BytesIO()
        with wave.open(out,"wb") as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(8000);w.writeframes(bytes(self.data))
        self.data.clear();self.granted=False
        return out.getvalue()
    def export_ogg_opus(self)->bytes:
        wav=self.export_wav()
        if not wav:return b""
        try:
            result=subprocess.run(["ffmpeg","-nostdin","-v","error","-i","pipe:0","-c:a","libopus",
                "-application","voip","-b:a","12k","-f","ogg","pipe:1"],input=wav,capture_output=True,timeout=20)
            if result.returncode==0 and result.stdout.startswith(b"OggS") and len(result.stdout)<=2*1024*1024:
                return result.stdout
        except (OSError,subprocess.TimeoutExpired):pass
        return b""
