"""Draft record-only integration; SYNTHETIC ONLY, no dialer/listener/Staff endpoint.

Ordinary conversational permission is distinct. A recording refusal consumes only
the recording offer; it is not passed through to the conversation's "no" handler.
An actual recipient/leg identity attestation is still a release blocker.
"""
from __future__ import annotations
import re,threading,uuid
from dataclasses import dataclass
from rose_media_bridge import ConsentRecorder,RecordingWitness
from spoken_consent import SpokenConsentStage,SpokenPermissionGuard,SpokenUtterance,normalize

NOTICE_SHA="5fa6d507dbc41e402d05b01239717a984820fa1e3094b5773e84b4e20f2e1028"
WITHDRAWAL_SHA="eb18905831c9ac94b0434af4b7c81d9bcd14aad413546d7626bb123ae429688d"
# Distinguish "ضبط نکنید" from a request to end the conversation itself.
_STOP_CALL=re.compile(r"(?:دیگ[ره].{0,15}تماس|تماس.{0,12}نگیر|تماس.{0,12}قطع|مکالمه.{0,16}(?:قطع|تمام|تموم|متوقف|ادامه نده)|(?:قطع|تمام|تموم|متوقف).{0,12}(?:تماس|مکالمه)|خداحافظ|مزاحم.{0,8}نش)")
_RECORD_ONLY=re.compile(r"ضبط|رکورد|رکوردینگ|صدا.{0,10}(?:ذخیره|نگیر)")
def stop_conversation(text:str)->bool:
    """Explicit scope to the call, not plain no to a record-only offer."""
    t=normalize(text)
    # Exact non-stop phrases: no grant to record and no premature hangup.
    # Mixed utterances with explicit opt-out must still stop.
    if re.fullmatch(r"(?:لطفا )?(?:(?:تماس|مکالمه)(?: رو| را)? قطع نکن(?:ید)?|(?:تماس|مکالمه) قطع (?:شد|شده|نشده)|قطع نکن(?:ید)?)(?: لطفا)?",t):
        return False
    if _STOP_CALL.search(t):return True
    # Bare command to end conversation, unless explicitly scoped to recording.
    return not _RECORD_ONLY.search(t) and bool(re.search(r"^(?:قطع کن(?:ید)?|بس کن(?:ید)?|ادامه نده(?:ید)?)$",t))

@dataclass(frozen=True)
class RecordingOutcome:
    recording:str # disabled, granted, declined, unclear, revoked, sealed, discarded
    continue_conversation:bool
    consume_as_recording_response:bool=True

class RecordingSessionV2:
    """Synthetic rehearsal integration only; real-remote identity proof absent.

    All methods are for the trusted in-process media/control loop, not HTTP
    payloads. 'synthetic' must never be inferred from customer speech. No actual
    SIP call route, public listener, recording endpoint or live player exists.
    """
    def __init__(self,call_uuid:uuid.UUID,uniqueid:str,conversation_permission:bool,*,mode="disabled"):
        if not isinstance(call_uuid,uuid.UUID) or not uniqueid:raise ValueError("bad call binding")
        if mode not in {"disabled","synthetic"}:raise ValueError("real recording is disabled")
        self.call_uuid=call_uuid;self.uniqueid=uniqueid
        self.conversation_permission=conversation_permission is True
        self.mode=mode;self.stage=None;self.guard=None;self.recorder=None
        self.withdrawal_completed=False;self.ended=False;self.sealed=False
        self.vault=None;self.lock=threading.RLock()
    def begin_offer(self)->RecordingOutcome:
        with self.lock:
            if self.mode!="synthetic" or not self.conversation_permission or self.stage is not None or self.ended:
                return RecordingOutcome("disabled",self.conversation_permission)
            self.stage=SpokenConsentStage(self.call_uuid,self.uniqueid,"record",NOTICE_SHA)
            return RecordingOutcome("pending",True)
    def withdrawal_notice_complete(self,sha:str)->bool:
        with self.lock:
            if self.stage is None or self.ended or sha!=WITHDRAWAL_SHA or self.withdrawal_completed:return False
            self.withdrawal_completed=True;return True
    def prompt_complete(self,sha:str,now:float)->bool:
        with self.lock:
            return bool(self.withdrawal_completed and self.stage and not self.ended and self.stage.prompt_completed(now,sha))
    def accept_response(self,utterance:SpokenUtterance,now:float,*,control_ok:bool,media_ok:bool,independent_asr_ok:bool)->RecordingOutcome:
        with self.lock:
            exact=isinstance(utterance,SpokenUtterance) and isinstance(utterance.text,str) and utterance.call_uuid==self.call_uuid and utterance.uniqueid==self.uniqueid
            continue_call=self.conversation_permission and not (exact and stop_conversation(utterance.text))
            if not continue_call:
                self.revoke();self.ended=True;return RecordingOutcome("declined",False)
            if self.mode!="synthetic" or self.stage is None or self.stage.completed_at is None or self.ended or self.recorder is not None:
                return RecordingOutcome("disabled",continue_call)
            decision=self.stage.decide(utterance,now)
            if not decision.receipt:return RecordingOutcome(decision.status,True)
            if not (control_ok is True and media_ok is True and independent_asr_ok is True):
                return RecordingOutcome("unclear",True)
            guard=SpokenPermissionGuard(self.call_uuid,self.uniqueid)
            if not guard.heartbeat(self.call_uuid,self.uniqueid,now,control_ok=control_ok,media_ok=media_ok,asr_monitor_ok=independent_asr_ok):
                return RecordingOutcome("unclear",True)
            # No recorder and no audio buffer exists before independent fresh receipt.
            rec=ConsentRecorder(self.call_uuid,self.uniqueid,NOTICE_SHA,lambda:guard.current(self._now),consent_mode="spoken")
            self._now=now
            if not rec.event(RecordingWitness(self.call_uuid,self.uniqueid,"prompt-completed",prompt_sha=NOTICE_SHA)) or not rec.grant_spoken(decision.receipt,now):
                rec.revoke();guard.stop();return RecordingOutcome("unclear",True)
            self.guard=guard;self.recorder=rec
            return RecordingOutcome("granted",True)
    def heartbeat(self,now:float,*,control_ok:bool,media_ok:bool,independent_asr_ok:bool)->bool:
        with self.lock:
            self._now=now
            if self.guard is None or self.ended:return False
            ok=self.guard.heartbeat(self.call_uuid,self.uniqueid,now,control_ok=control_ok,media_ok=media_ok,asr_monitor_ok=independent_asr_ok)
            if not ok:self.revoke()
            return ok
    def after_send(self,caller:bytes,outgoing:bytes,now:float)->bool:
        with self.lock:
            self._now=now
            if self.recorder is None or self.ended:return False
            if not self.guard.current(now):
                self.revoke();return False
            # Invoked only after outgoing media send succeeded. Never route to a listener.
            if not self.recorder.append(caller,outgoing):
                self.revoke();return False
            return True
    def observe(self,utterance:SpokenUtterance,now:float)->RecordingOutcome:
        with self.lock:
            exact=isinstance(utterance,SpokenUtterance) and isinstance(utterance.text,str) and utterance.call_uuid==self.call_uuid and utterance.uniqueid==self.uniqueid
            if not exact:
                self.revoke();return RecordingOutcome("revoked",self.conversation_permission)
            continue_call=self.conversation_permission and not stop_conversation(utterance.text)
            self._now=now
            if not continue_call:
                self.revoke();self.ended=True;return RecordingOutcome("revoked",False)
            if self.guard is None or self.recorder is None:
                return RecordingOutcome("disabled",True)
            if not self.guard.observe(utterance,now):
                self.revoke()
                # A record-specific withdrawal is consumed; unrelated uncertain speech still
                # goes to the ordinary dialogue controller, which can clarify independently.
                return RecordingOutcome("revoked",True,bool(_RECORD_ONLY.search(normalize(utterance.text))))
            # Normal speech proceeds to the ordinary brain, no privacy-sensitive log.
            return RecordingOutcome("granted",True,consume_as_recording_response=False)
    def revoke(self):
        with self.lock:
            if self.guard:self.guard.stop()
            if self.recorder:self.recorder.revoke()
            if self.sealed and self.vault:self.vault.revoke_internal(self.call_uuid)
            self.sealed=False
    def finish(self,evt:RecordingWitness,now:float,*,normal_end:bool,pending_asr:bool,vault,owner_id:str):
        with self.lock:
            self._now=now
            if self.ended or self.recorder is None or normal_end is not True or pending_asr is not False or not self.guard.current(now):
                self.revoke();self.ended=True;return RecordingOutcome("discarded",False)
            self.ended=True
            if not isinstance(evt,RecordingWitness) or evt.event!="Hangup" or not self.recorder.event(evt):
                self.revoke();return RecordingOutcome("discarded",False)
            data=self.recorder.export_ogg_opus()
            if not data:
                self.revoke();return RecordingOutcome("discarded",False)
            try:
                vault.seal_synthetic(self.call_uuid,owner_id,data);self.vault=vault;self.sealed=True
            except Exception:
                self.revoke();return RecordingOutcome("discarded",False)
            finally:data=b""
            return RecordingOutcome("sealed",False)
