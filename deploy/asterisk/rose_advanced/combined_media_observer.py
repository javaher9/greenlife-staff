"""Synthetic-only bridge for common, successfully sent, per-call PCM.

One trusted controller may offer independent record/listen grants. This
observer does not originate calls, run telephony, accept network payloads,
authenticate a real remote participant, or enable production use.
"""
from __future__ import annotations
import base64
import re
import threading
from recording_v2 import RecordingSessionV2, stop_conversation
from spoken_consent import SpokenModeReceipt, SpokenPermissionGuard, SpokenUtterance
from rose_media_bridge import RecordingWitness
from live_audiosocket_adapter import mix

class CombinedObserver:
    def __init__(self, record:RecordingSessionV2, worker, assistant:str, *,listen_prompt_sha:str,mode="disabled"):
        if mode not in {"disabled","synthetic"} or record.mode!=mode:
            raise ValueError("production unavailable")
        if assistant not in {"rose","yasaman","camellia","davoodi"}:
            raise ValueError("unknown assistant")
        if not isinstance(listen_prompt_sha,str) or not re.fullmatch("[0-9a-f]{64}",listen_prompt_sha):
            raise ValueError("exact trusted prompt digest required")
        self.record=record;self.worker=worker;self.assistant=assistant;self.mode=mode;self.prompt_sha=listen_prompt_sha
        self.call_id=None;self.lease=None;self.guard=None;self.closed=False
        self._attempted=False;self._lock=threading.RLock()
    def listen(self,receipt:SpokenModeReceipt,now:float,*,control_ok:bool,media_ok:bool,asr_ok:bool)->bool:
        with self._lock:
            if self.closed or self._attempted or self.mode!="synthetic" or not self.record.conversation_permission:
                return False
            self._attempted=True
            if not isinstance(receipt,SpokenModeReceipt) or receipt.call_uuid!=self.record.call_uuid or receipt.uniqueid!=self.record.uniqueid:
                return False
            if not receipt.consume(self.record.call_uuid.bytes,now,purpose="listen",uniqueid=self.record.uniqueid,prompt_sha=self.prompt_sha):
                return False
            guard=SpokenPermissionGuard(self.record.call_uuid,self.record.uniqueid)
            if not guard.heartbeat(self.record.call_uuid,self.record.uniqueid,now,control_ok=control_ok,media_ok=media_ok,asr_monitor_ok=asr_ok):
                return False
            try:
                response=self.worker.open_call(self.assistant)
                self.call_id,self.lease=response["call_id"],response["worker_lease"]
                if self.worker.consent(self.call_id,self.lease,"listen",True,"listen-v1")!={"listen":True,"join":False}:
                    raise ValueError("unexpected consent state")
                self.guard=guard
                return True
            except Exception:
                guard.stop()
                self.stop_listen()
                return False
    def stop_listen(self):
        with self._lock:
            if self.guard:self.guard.stop()
            if self.call_id and self.lease:
                try:self.worker.end(self.call_id,self.lease)
                except Exception:pass
            self.call_id=self.lease=None
    def heartbeat(self,now:float,*,control_ok:bool,media_ok:bool,asr_ok:bool):
        with self._lock:
            if self.closed:return
            self.record.heartbeat(now,control_ok=control_ok,media_ok=media_ok,independent_asr_ok=asr_ok)
            if self.guard and not self.guard.heartbeat(self.record.call_uuid,self.record.uniqueid,now,control_ok=control_ok,media_ok=media_ok,asr_monitor_ok=asr_ok):
                self.stop_listen()
    def observe(self,u:SpokenUtterance,now:float)->bool:
        with self._lock:
            if self.closed:return False
            result=self.record.observe(u,now)
            if self.guard and not self.guard.observe(u,now):
                self.stop_listen()
            if not result.continue_conversation:
                self.stop_listen()
                self.closed=True
            return result.continue_conversation
    def after_send(self,caller:bytes,outgoing:bytes,now:float):
        """Call only after successful remote send. Never writes into the call."""
        with self._lock:
            if self.closed or self.mode!="synthetic":return False,False
            if type(caller) is not bytes or type(outgoing) is not bytes or len(caller)!=320 or len(outgoing)!=320:
                self.record.revoke();self.stop_listen();return False,False
            record_ok=self.record.after_send(caller,outgoing,now)
            listen_ok=False
            if self.call_id and self.guard:
                if not self.guard.current(now):
                    self.stop_listen()
                else:
                    try:
                        r=self.worker.worker_exchange(self.call_id,self.lease,[base64.b64encode(mix(caller,outgoing)).decode()])
                        if r!={"joined":False,"generation":0,"frames":[]}:
                            raise ValueError("unexpected join or injection")
                        listen_ok=True
                    except Exception:
                        self.stop_listen()
            return record_ok,listen_ok
    def finish(self,evt:RecordingWitness,now:float,*,normal_end:bool,pending_asr:bool,vault,owner_id:str):
        with self._lock:
            self.stop_listen()
            self.closed=True
            return self.record.finish(evt,now,normal_end=normal_end,pending_asr=pending_asr,vault=vault,owner_id=owner_id)
