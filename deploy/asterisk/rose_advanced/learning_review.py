"""Isolated, consented generalized-question review pipeline, not model training.

No raw transcript/audio, patient facts, contact identifiers, free-text model
output, local persistence, network transport or production capture. A trusted
controller may carry the four-field payload to the existing Staff reviewed
question inbox only after independent authorization and completed normal end.
"""
from __future__ import annotations
import re,threading,uuid
from spoken_consent import SpokenConsentStage,SpokenUtterance,SpokenModeReceipt,SpokenPermissionGuard,normalize
from rose_advanced import gate,Decision
from rose_media_bridge import RecordingWitness

# Text direction for later independent prompt/audio approval. The synthetic
# test supplies a separate exact prompt digest; never use this as audible proof.
LEARNING_PROMPT_FA="اجازه می‌دین فقط نوع سؤال عمومی‌تون، بدون اسم، شماره، صدا یا اطلاعات پزشکی، برای بررسی آقای دکتر نگه داشته بشه تا پاسخ‌ها بهتر بشن؟ این اجازه جدا از ضبطه؛ اگر تمایل ندارید مشکلی نیست."
ASSISTANTS=frozenset({"rose","davoodi","yasaman","camellia"})
_ALLOWED_CHARS=re.compile(r"^[\u0621-\u063a\u0641-\u064a\u067e\u0686\u0698\u06a9\u06af\u06cc\u064b-\u0652\u200c ،,.؟?!]+$")
_NEGATIVE_LEARNING=re.compile(r"(?:آموزش|یادگیری|سوال|سؤال|اطلاعات|پاسخ).{0,35}(?:نکن|نگه ندار|نفرست|ذخیره نش|استفاده نش|نخواه)|(?:ذخیره|ثبت|ارسال|استفاده).{0,18}(?:نکن|نشه|نشود)")
# Exact finite aliases, not keyword search or redaction. Even an unfamiliar
# otherwise innocent phrase is not exported; reviewer may expand separately.
_QUESTIONS={
 "شرایط پرداخت اقساطی چیست؟":("شرایط پرداخت اقساطی چیست؟","قسطی هم دارید؟","اقساطی هم دارید؟","آیا پرداخت اقساطی دارید؟","آیا امکان پرداخت اقساطی وجود دارد؟"),
 "آیا مجموعه پارکینگ دارد؟":("آیا مجموعه پارکینگ دارد؟","پارکینگ دارید؟","پارکینگ دارین؟","جای پارک دارید؟","جای پارک دارین؟"),
 "ساعت کاری مجموعه چه زمانی است؟":("ساعت کاری مجموعه چه زمانی است؟","ساعت کاری شما چنده؟","ساعت کاری مجموعه چنده؟","چه ساعتی باز هستید؟","جمعه باز هستید؟","جمعه بازین؟"),
}
_BY_ALIAS={normalize(s):key for key,aliases in _QUESTIONS.items() for s in aliases}

def _payload(assistant,key):
    if assistant not in ASSISTANTS or key not in _QUESTIONS:
        raise ValueError("reviewed general key required")
    return {"assistant":assistant,"question":key,"generalized":True,"consent":True}

class LearningSession:
    """Only synthetic per-call controller-owned state. Never logs speech.
    Explicit learning purpose; ordinary conversation/record/listen yes is not
    transferable. At most 3 approved generic signals, only after normal end.
    """
    def __init__(self,assistant,call_uuid,uniqueid,prompt_sha,*,mode="disabled"):
        if mode!="synthetic" or type(assistant)is not str or assistant not in ASSISTANTS:
            raise ValueError("synthetic learning rehearsal only")
        self.assistant=assistant;self.call_uuid=call_uuid;self.uniqueid=uniqueid
        self.stage=SpokenConsentStage(call_uuid,uniqueid,"learning",prompt_sha)
        self.guard=SpokenPermissionGuard(call_uuid,uniqueid)
        self._keys=set();self._granted=False;self._finished=False;self._attempted=False
        self._lock=threading.RLock()
    def prompt_complete(self,now,prompt_sha):
        with self._lock:
            if self._finished or self._attempted:return False
            return self.stage.prompt_completed(now,prompt_sha)
    def accept(self,utterance,now,*,control_ok,media_ok,asr_ok):
        with self._lock:
            if self._finished or self._attempted:return False
            self._attempted=True
            d=self.stage.decide(utterance,now)
            receipt=d.receipt
            usable=isinstance(receipt,SpokenModeReceipt) and receipt.consume(
                self.call_uuid.bytes,now,purpose="learning",uniqueid=self.uniqueid,prompt_sha=self.stage.prompt_sha)
            self._granted=bool(usable and self.guard.heartbeat(self.call_uuid,self.uniqueid,now,
                control_ok=control_ok,media_ok=media_ok,asr_monitor_ok=asr_ok))
            return self._granted
    def heartbeat(self,call_uuid,uniqueid,now,*,control_ok,media_ok,asr_ok):
        with self._lock:
            if self._finished or not self._granted:return False
            if not self.guard.heartbeat(call_uuid,uniqueid,now,control_ok=control_ok,media_ok=media_ok,asr_monitor_ok=asr_ok):
                self.revoke();return False
            return True
    def revoke(self):
        with self._lock:
            self._granted=False;self._keys.clear();self.guard.stop()
    def observe(self,utterance,decision,now,*,reviewed_answer_available):
        """Call for *every* trusted caller-only completed turn after grant.
        Existing withdrawal guard checks timing/identity/uncertainty first.
        The raw utterance is a transient argument, never assigned or persisted.
        The outbound value can only be a prewritten general question constant.
        """
        with self._lock:
            if self._finished or not self._granted:return False
            if not isinstance(utterance,SpokenUtterance) or utterance.purpose!="withdrawal":
                self.revoke();return False
            if (not self.guard.current(now) or not self.guard.observe(utterance,now)
                or _NEGATIVE_LEARNING.search(normalize(utterance.text))):
                self.revoke();return False
            if (not isinstance(decision,Decision) or decision.ended or decision.intent in {"optout","decline","limit","silence_limit"}):
                self.revoke();return False
            if (decision.intent not in {"unknown","installment"} or decision.requested_action is not None
                or reviewed_answer_available is not False or len(utterance.text)>220
                or not _ALLOWED_CHARS.fullmatch(utterance.text)
                or any(c<.90 for c in utterance.word_confidences)):
                return False
            t=normalize(utterance.text)
            if gate(t) in {"privacy","private_input","medical","optout"}:return False
            key=_BY_ALIAS.get(t)
            if key is None:return False
            before=len(self._keys);self._keys.add(key)
            return len(self._keys)>before
    def finish(self,witness,now,*,normal_end,pending_asr):
        """Return one-shot review payloads only on a verified normal end.
        No transport, retry or storage. An opt-out or any failure discards all.
        """
        with self._lock:
            if self._finished:return ()
            self._finished=True
            allowed=(self._granted and normal_end is True and pending_asr is False
                and isinstance(witness,RecordingWitness) and witness.call_id==self.call_uuid
                and witness.uniqueid==self.uniqueid and witness.event=="Hangup"
                and self.guard.current(now))
            payloads=tuple(_payload(self.assistant,key) for key in sorted(self._keys)) if allowed else ()
            self.revoke()
            return payloads
