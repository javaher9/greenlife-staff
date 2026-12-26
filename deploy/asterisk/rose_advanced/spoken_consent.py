"""Scoped spoken consent; synthetic/isolated controller only, no phone or recorder I/O."""
from __future__ import annotations
import json,math,re,threading,uuid
from dataclasses import dataclass

PURPOSES=frozenset({"listen","join","record","learning"})
HIGH_CONFIDENCE=.90
_ISSUER=object()
def normalize(text:str)->str:
    t=text.translate(str.maketrans("يك","یک")).replace("\u200c"," ").replace("\u200f"," ")
    t=re.sub(r"[\u064b-\u065f\u0670\u0640]","",t)
    t=re.sub(r"[،,.؟?!؛:]+"," ",t)
    return re.sub(r"\s+"," ",t).strip().lower()
_YES=frozenset(("بله","آره","اره","بلی","بله اجازه می دم","بله اجازه میدم",
                "بله اجازه می دهم","بله اجازه میدهم","آره اجازه می دم","آره اجازه میدم",
                "اره اجازه می دم","اره اجازه میدم","yes"))
_NEGATIVE=re.compile(r"(?:^|\s)(?:نه|خیر|نخیر|نمی\s*خوا(?:م|هم)|نمی\s*خواه(?:م|یم)|نمی\s*دم|نمی\s*دهم|نمی\s*خوام|نه\s*ممنون)(?:\s|$)|ضبط.{0,12}نکن|نگیر|گوش.{0,12}نده|وارد.{0,12}نش|منصرف|لغو|متوقف|قطع\s*کن|بس\s*کن|ادامه.{0,12}نده|\bno\b")
_AMBIGUOUS=re.compile(r"شاید|نمی\s*دونم|نمی\s*دانم|ولی|اما|مطمئن نیست|بعد[اًا]|احتمال|فکر\s*کنم")
def _stamp(v):return type(v) in {float,int} and math.isfinite(v) and v>=0
def _sha(s):return type(s) is str and re.fullmatch("[0-9a-f]{64}",s) is not None
@dataclass(frozen=True)
class SpokenUtterance:
    call_uuid:uuid.UUID
    uniqueid:str
    purpose:str
    text:str
    word_confidences:tuple[float,...]
    started_at:float
    ended_at:float
    speech_detected:bool=True
    stage_id:uuid.UUID|None=None
    single_remote_turn_verified:bool=False
@dataclass(frozen=True)
class ConsentDecision:
    status:str
    receipt:SpokenModeReceipt|None=None

class SpokenModeReceipt:
    """Internal, one shot, explicit purpose; never constructed by an HTTP caller."""
    def __init__(self,issuer,call_uuid,uniqueid,purpose,prompt_sha,granted_at,expires,stage_id):
        if issuer is not _ISSUER:raise ValueError("trusted spoken gate required")
        self.call_uuid=call_uuid;self.uniqueid=uniqueid;self.purpose=purpose
        self.prompt_sha=prompt_sha;self.granted_at=granted_at;self.expires=expires;self.stage_id=stage_id
        self._used=False;self._lock=threading.Lock()
    def consume(self,match:bytes,now:float,*,purpose:str,uniqueid:str,prompt_sha:str)->bool:
        with self._lock:
            if (self._used or type(match)is not bytes or match!=self.call_uuid.bytes or not _stamp(now)
                or not self.granted_at<=now<self.expires or self.purpose!=purpose
                or self.uniqueid!=uniqueid or self.prompt_sha!=prompt_sha):return False
            self._used=True
            return True

def spoken_status(utterance:SpokenUtterance)->str:
    # Refusal wins even at low confidence. A word fragment/LLM prediction cannot grant.
    if not isinstance(utterance,SpokenUtterance) or not isinstance(utterance.text,str):return "unclear"
    t=normalize(utterance.text)
    if _NEGATIVE.search(t):return "declined"
    if not t or utterance.speech_detected is not True or utterance.single_remote_turn_verified is not True or _AMBIGUOUS.search(t) or t not in _YES:return "unclear"
    confidence=utterance.word_confidences
    if (type(confidence)is not tuple or len(confidence)!=len(t.split()) or not confidence
        or any(type(v)not in {int,float} or not math.isfinite(v) or not HIGH_CONFIDENCE<=v<=1 for v in confidence)):
        return "unclear"
    return "granted"

class SpokenConsentStage:
    """Exactly one positive question, one fresh post-playback spoken response.
    A controller must attest completed playback of the private approved prompt
    and discard all pre/during-prompt audio; no barge-in or previous yes is reused.
    """
    def __init__(self,call_uuid:uuid.UUID,uniqueid:str,purpose:str,prompt_sha:str):
        if (not isinstance(call_uuid,uuid.UUID) or type(uniqueid)is not str or not uniqueid or len(uniqueid)>128
            or purpose not in PURPOSES or not _sha(prompt_sha)):raise ValueError("invalid purpose binding")
        self.call_uuid=call_uuid;self.uniqueid=uniqueid;self.purpose=purpose;self.prompt_sha=prompt_sha
        self.stage_id=uuid.uuid4()
        self.completed_at=None;self._used=False;self._lock=threading.Lock()
    def prompt_completed(self,now:float,prompt_sha:str)->bool:
        with self._lock:
            if self._used or self.completed_at is not None or not _stamp(now) or prompt_sha!=self.prompt_sha:return False
            self.completed_at=float(now)
            return True
    def decide(self,utterance:SpokenUtterance,now:float)->ConsentDecision:
        with self._lock:
            if self._used:return ConsentDecision("unclear")
            self._used=True # no automatic retry; new explicit question needs a new stage
            if (self.completed_at is None or not _stamp(now) or not isinstance(utterance,SpokenUtterance)
                or utterance.call_uuid!=self.call_uuid or utterance.uniqueid!=self.uniqueid
                or utterance.purpose!=self.purpose or utterance.stage_id!=self.stage_id
                or not _stamp(utterance.started_at) or not _stamp(utterance.ended_at)
                or not self.completed_at<utterance.started_at<utterance.ended_at<=now<=self.completed_at+10
                or utterance.ended_at-utterance.started_at>5):
                return ConsentDecision("unclear")
            status=spoken_status(utterance)
            if status!="granted":return ConsentDecision(status)
            return ConsentDecision(status,SpokenModeReceipt(_ISSUER,self.call_uuid,self.uniqueid,self.purpose,
                  self.prompt_sha,now,now+45,self.stage_id))

class SpokenConsentReceipt:
    """Duck-typed input to the separate #534 adapter. Listen and join remain separate.
    The manager's presence must still be announced before join, not merely requested.
    """
    def __init__(self,listen_receipt:SpokenModeReceipt,join_receipt:SpokenModeReceipt|None=None,join_announced:bool=False):
        if not isinstance(listen_receipt,SpokenModeReceipt) or listen_receipt.purpose!="listen":
            raise ValueError("explicit listening consent required")
        if join_receipt is not None and (not isinstance(join_receipt,SpokenModeReceipt)
           or join_receipt.purpose!="join" or join_receipt.call_uuid!=listen_receipt.call_uuid
           or join_receipt.uniqueid!=listen_receipt.uniqueid or join_receipt.stage_id==listen_receipt.stage_id):
            raise ValueError("independent join permission required")
        self.listen=listen_receipt;self.join=join_receipt;self.join_announced=join_announced is True
    def consume(self,match:bytes,now:float)->bool:
        if not self.listen.consume(match,now,purpose="listen",uniqueid=self.listen.uniqueid,prompt_sha=self.listen.prompt_sha):
            raise ValueError("spoken listen consent unavailable")
        if self.join is None or not self.join_announced:return False
        return self.join.consume(match,now,purpose="join",uniqueid=self.join.uniqueid,prompt_sha=self.join.prompt_sha)

def transcribe_spoken(pcm16k:bytes,vosk_model)->tuple[str,tuple[float,...]]:
    """Unconstrained ASR, all word confidence values, never a forced yes/no grammar."""
    from vosk import KaldiRecognizer
    if type(pcm16k)is not bytes or not pcm16k or len(pcm16k)%2 or len(pcm16k)>16000*2*5:return "",()
    rec=KaldiRecognizer(vosk_model,16000);rec.SetWords(True)
    parts=[]
    for i in range(0,len(pcm16k),3200):
        if rec.AcceptWaveform(pcm16k[i:i+3200]):parts.append(json.loads(rec.Result()))
    parts.append(json.loads(rec.FinalResult()))
    text=" ".join(p.get("text","") for p in parts).strip()
    values=tuple(float(w.get("conf",0)) for p in parts for w in p.get("result",[]))
    return text,values

class SpokenPermissionGuard:
    """Continuous independent withdrawal input; no mixing/speech generation/actual recording.
    Trusted controller supplies caller-only media heartbeats and completed VAD/ASR
    observations, even while a manager joins. Any failure, explicit stop, ambiguous
    possible refusal or uncertain speech revokes all modes. Silence is not a new grant.
    """
    def __init__(self,call_uuid:uuid.UUID,uniqueid:str,*,max_heartbeat_age=1.0):
        if not isinstance(call_uuid,uuid.UUID) or not uniqueid or type(max_heartbeat_age) not in {int,float} or not 0<max_heartbeat_age<=2:
            raise ValueError("invalid guard")
        self.call_uuid=call_uuid;self.uniqueid=uniqueid;self.max_age=max_heartbeat_age
        self.last=None;self.last_observed_end=None;self.revoked=False;self._lock=threading.Lock()
    def heartbeat(self,call_uuid,uniqueid,now,*,control_ok:bool,media_ok:bool,asr_monitor_ok:bool):
        with self._lock:
            if (call_uuid!=self.call_uuid or uniqueid!=self.uniqueid or not _stamp(now)
                or control_ok is not True or media_ok is not True or asr_monitor_ok is not True
                or (self.last is not None and (now<self.last or now-self.last>self.max_age))):
                self.revoked=True
            if not self.revoked:self.last=now
            return not self.revoked
    def observe(self,utterance:SpokenUtterance,now:float):
        with self._lock:
            if (not isinstance(utterance,SpokenUtterance) or utterance.call_uuid!=self.call_uuid
                or utterance.uniqueid!=self.uniqueid or utterance.purpose!="withdrawal" or utterance.stage_id is not None
                or not _stamp(now) or not _stamp(utterance.started_at)
                or not _stamp(utterance.ended_at) or not utterance.started_at<utterance.ended_at<=now
                or now-utterance.ended_at>2 or not isinstance(utterance.text,str)
                or (self.last_observed_end is not None and utterance.started_at<self.last_observed_end)):
                self.revoked=True;return False
            self.last_observed_end=utterance.ended_at
            t=normalize(utterance.text)
            # A contradictory or malformed observation cannot count as silence.
            confidence=utterance.word_confidences
            detected=utterance.speech_detected
            verified=utterance.single_remote_turn_verified
            if (_NEGATIVE.search(t) or type(detected) is not bool or type(verified) is not bool
                or type(confidence) is not tuple
                or (not detected and (t or confidence))
                or (detected and (not verified or not t or not confidence
                    or len(confidence)!=len(t.split())
                    or any(type(c) not in {int,float} or not math.isfinite(c) or c<.80 or c>1 for c in confidence)))):
                self.revoked=True
            return not self.revoked
    def current(self,now:float)->bool:
        with self._lock:
            if not _stamp(now) or self.last is None or not 0<=now-self.last<=self.max_age:
                self.revoked=True
            return not self.revoked
    def stop(self):
        with self._lock:self.revoked=True
