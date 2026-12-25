"""Typed, isolated action routing for Rose/Davoodi. No live I/O or arbitrary tools."""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import datetime as dt
import hashlib, json, re, uuid, threading
from enum import Enum
from typing import Protocol

ASSISTANTS=frozenset({"rose","davoodi"})
FAQ_ASSISTANTS=ASSISTANTS|frozenset({"yasaman","camellia"})
class Action(str,Enum):
    BMI="BMI"
    SLOTS="SLOTS"
    BOOK="BOOK"
@dataclass(frozen=True)
class ApprovedReply:
    # Construct by a trusted authenticated Staff controller, never from ASR/model text.
    assistant:str
    body:str
    approved:bool
    action_code:Action|None=None
    controlled_template:bool=False
@dataclass(frozen=True)
class ParsedReply:
    spoken:str
    action:Action|None
def parse_approved_reply(reply:ApprovedReply,assistant:str)->ParsedReply:
    if (not isinstance(reply,ApprovedReply) or reply.approved is not True or assistant not in FAQ_ASSISTANTS
        or reply.assistant not in {"all",assistant} or not isinstance(reply.body,str)
        or not 1<=len(reply.body)<=2400):
        raise ValueError("reviewed knowledge required")
    text=reply.body.strip()
    if reply.action_code is not None and (assistant not in ASSISTANTS or not isinstance(reply.action_code,Action)):
        raise ValueError("typed allowlist action required for action-enabled assistant")
    m=re.fullmatch(r"([^\[\]]+?)\s*\[ACTION:(BMI|SLOTS|BOOK)\]",text,flags=re.S)
    if m:
        if assistant not in ASSISTANTS:raise ValueError("assistant action not enabled")
        if reply.controlled_template is not True or reply.action_code is not Action(m.group(2)):
            raise ValueError("untrusted template or action mismatch")
        spoken=m.group(1).strip()
        if not spoken:raise ValueError("missing spoken answer")
        return ParsedReply(spoken,reply.action_code)
    if "[ACTION:" in text or reply.controlled_template:raise ValueError("unknown or multiple template directive")
    # Ordinary Staff-bank brackets are human annotations only. Silently remove them
    # from spoken text, never interpret them. Action comes from independent typed metadata.
    spoken=re.sub(r"\[[^\[\]]{1,500}\]","",text).strip()
    if not spoken or "[" in spoken or "]" in spoken:raise ValueError("malformed annotation")
    return ParsedReply(spoken,reply.action_code)

_DIGITS=str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩","01234567890123456789")
def _decimal(raw:str,lo:Decimal,hi:Decimal)->Decimal:
    if type(raw) is not str or not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,2})?",raw.translate(_DIGITS).replace("٫",".")):
        raise ValueError("explicit numeric measurement required")
    val=Decimal(raw.translate(_DIGITS).replace("٫","."))
    if not lo<=val<=hi:raise ValueError("measurements outside rehearsal bounds")
    return val
def _digest(values)->str:
    return hashlib.sha256(json.dumps(values,ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()).hexdigest()
@dataclass(frozen=True)
class Measurements:
    age_years:int
    height_cm:str
    weight_kg:str
    adult_general_context:bool
    def normalized(self):
        if type(self.age_years) is not int or not 20<=self.age_years<=120 or self.adult_general_context is not True:
            raise ValueError("adult general screening only, otherwise professional assessment")
        h=_decimal(self.height_cm,Decimal(90),Decimal(250))
        w=_decimal(self.weight_kg,Decimal(25),Decimal(350))
        return int(self.age_years),str(h.normalize()),str(w.normalize())
    def digest(self):
        return _digest(list(self.normalized()))
@dataclass(frozen=True)
class MeasurementConfirmation:
    session_id:uuid.UUID
    exact_digest:str
    confirmed:bool
    mode:str="synthetic_text"
@dataclass(frozen=True)
class BmiResult:
    bmi:str
    approx_range_low_kg:str
    approx_range_upper_exclusive_kg:str
    not_diagnosis:bool=True
    reference:str="CDC adult BMI categories (20+): 18.5 to <25"
    @property
    def typed_text(self):
        return (f"BMI تقریبی شما {self.bmi} است. برای قد تأییدشده، بازه مرجع معمول بزرگسالان "
                f"تقریباً {self.approx_range_low_kg} تا کمتر از {self.approx_range_upper_exclusive_kg} کیلوگرم است. "
                "این فقط ابزار غربالگری است؛ تشخیص، وزن هدف یا توصیه درمانی نیست.")
def calculate_bmi(session_id:uuid.UUID,measurements:Measurements,confirmation:MeasurementConfirmation)->BmiResult:
    if (not isinstance(session_id,uuid.UUID) or not isinstance(measurements,Measurements) or not isinstance(confirmation,MeasurementConfirmation)
        or confirmation.session_id!=session_id or confirmation.confirmed is not True
        or confirmation.mode!="synthetic_text" or confirmation.exact_digest!=measurements.digest()):
        raise ValueError("exact measurement confirmation required")
    _,h,w=measurements.normalized()
    m=Decimal(h)/100;kg=Decimal(w);squared=m*m
    rounded=lambda v:format(v.quantize(Decimal(".1"),rounding=ROUND_HALF_UP),".1f")
    return BmiResult(rounded(kg/squared),rounded(Decimal("18.5")*squared),rounded(Decimal("25")*squared))
@dataclass(frozen=True)
class Slot:
    center_id:int
    center_name:str
    date_iso:str
    time:str
    timezone:str="Asia/Tehran"
    jalali:str=""
    def __post_init__(self):
        if (type(self.center_id) is not int or self.center_id<=0 or type(self.center_name) is not str
            or not self.center_name.strip() or len(self.center_name)>120 or type(self.jalali) is not str or len(self.jalali)>40):
            raise ValueError("invalid verified center")
        if type(self.date_iso) is not str or dt.date.fromisoformat(self.date_iso).isoformat()!=self.date_iso:
            raise ValueError("invalid date")
        if type(self.time) is not str or not re.fullmatch(r"(?:09|1[0-7]):(?:00|15|30|45)|18:00",self.time):
            raise ValueError("invalid Staff quarter-hour")
        if self.timezone!="Asia/Tehran":raise ValueError("local Staff calendar timezone required")
    def identity(self):
        return [self.center_id,self.date_iso,self.time,self.timezone]
    @property
    def typed_text(self):
        return f"مجموعه {self.center_name}، تاریخ {self.jalali or self.date_iso} ({self.date_iso})، ساعت {self.time} به وقت تهران."
@dataclass(frozen=True)
class Offer:
    session_id:uuid.UUID
    assistant:str
    offer_id:uuid.UUID
    slot:Slot
    digest:str
    @property
    def typed_text(self):
        return self.slot.typed_text+" آیا همین تاریخ و ساعت و همین مجموعه را تأیید می‌کنید؟"
@dataclass(frozen=True)
class SlotConfirmation:
    session_id:uuid.UUID
    offer_id:uuid.UUID
    exact_digest:str
    confirmed:bool
    recipient_consent:bool
    exact_offer_disclosed:bool
    mode:str="synthetic_text"
@dataclass(frozen=True)
class DryRunReceipt:
    assistant:str
    request_id:uuid.UUID
    slot:Slot
    state:str
    persisted:bool=False
    appointment_id:None=None
    @property
    def countable(self):return False
    @property
    def typed_text(self):
        if self.state=="dry_run_available":return "این زمان در بررسی آزمایشی Staff آزاد بود، اما نوبت ثبت یا نگه داشته نشده و ممکن است تغییر کند."
        return "این زمان دیگر آزاد نیست؛ نوبتی ثبت نشده است."

class CalendarReadOnly(Protocol):
    # The Staff implementation returns real calendar availability; no write method exists.
    def available(self,center_id:int,date_iso:str)->tuple[Slot,...]:...
    def final_check(self,slot:Slot)->bool:...

class ActionSession:
    """Explicitly rehearsal-only. No method has patient identity/phone or a write client."""
    def __init__(self,assistant:str,calendar:CalendarReadOnly,*,mode:str):
        if type(assistant)is not str or assistant not in ASSISTANTS or mode!="isolated_rehearsal": raise ValueError("isolated rehearsal only")
        self.assistant=assistant;self.calendar=calendar
        self.session_id=uuid.uuid4();self.current_offer=None
        self._receipts={};self._closed=False
        self._disclosed_options=();self._lock=threading.RLock()
    def invalidate_offer(self):
        with self._lock:self.current_offer=None;self._disclosed_options=()
    def stop(self):
        with self._lock:
            self._closed=True;self.invalidate_offer();self._receipts.clear()
    def lookup(self,center:int,day:str)->tuple[Slot,...]:
        with self._lock:
            if self._closed:raise ValueError("session closed")
            # Any attempted new lookup replaces the earlier offer, even when
            # the new input or calendar request fails.
            self.invalidate_offer()
            if type(center)is not int or center<=0 or type(day)is not str or dt.date.fromisoformat(day).isoformat()!=day:
                raise ValueError("confirmed center and calendar day required")
            slots=self.calendar.available(center,day)
            if type(slots)is not tuple or len(slots)>37 or any(type(s)is not Slot or s.center_id!=center or s.date_iso!=day for s in slots):
                raise ValueError("invalid Staff availability response")
            unique={}
            for slot in slots:
                if slot.time in unique and unique[slot.time]!=slot:
                    raise ValueError("conflicting Staff availability response")
                unique[slot.time]=slot
            self._disclosed_options=tuple(unique[k] for k in sorted(unique))
            return self._disclosed_options
    def offer(self,slot:Slot)->Offer:
        with self._lock:
            self.current_offer=None
            if self._closed or type(slot)is not Slot or slot not in self._disclosed_options:
                raise ValueError("select only verified Staff slot")
            if len(self._receipts)>=20:
                self.invalidate_offer()
                raise ValueError("isolated session receipt limit")
            key=uuid.uuid4()
            digest=_digest([str(self.session_id),self.assistant,str(key),slot.center_name,slot.jalali,*slot.identity()])
            self.current_offer=Offer(self.session_id,self.assistant,key,slot,digest)
            return self.current_offer
    def confirm_dry_run(self,c:SlotConfirmation)->DryRunReceipt:
        with self._lock:
            offer=self.current_offer
            if (isinstance(c,SlotConfirmation) and offer is not None and c.session_id==self.session_id
                and c.offer_id==offer.offer_id and c.exact_digest==offer.digest
                and (c.confirmed is not True or c.recipient_consent is not True)):
                self.invalidate_offer()
                raise ValueError("caller declined; prior offer withdrawn")
            if (self._closed or not isinstance(c,SlotConfirmation) or c.session_id!=self.session_id
                or c.confirmed is not True or c.recipient_consent is not True
                or c.exact_offer_disclosed is not True or c.mode!="synthetic_text"):
                raise ValueError("exact caller consent required; dynamic audio not wired")
            if not offer or c.offer_id!=offer.offer_id or c.exact_digest!=offer.digest:
                raise ValueError("offer changed or invalid")
            if offer.offer_id in self._receipts:return self._receipts[offer.offer_id]
            # Serialise duplicate confirmations in this isolated session.
            # Final check never creates or holds a slot.
            state="dry_run_available" if self.calendar.final_check(offer.slot) is True else "slot_conflict"
            receipt=DryRunReceipt(self.assistant,offer.offer_id,offer.slot,state)
            self._receipts[offer.offer_id]=receipt
            return receipt
    def dispatch(self,reply:ApprovedReply,*,requested_action:Action|None=None,measurements=None,measurement_confirmation=None,center=None,day=None,slot_confirmation=None):
        """Fixed action switch; neither model output nor bracket text supplies args."""
        if self._closed:raise ValueError("session closed")
        p=parse_approved_reply(reply,self.assistant)
        if p.action is None:return p.spoken,None
        if not isinstance(requested_action,Action) or requested_action is not p.action:
            raise ValueError("action not requested by typed controller")
        if p.action is Action.BMI:return p.spoken,calculate_bmi(self.session_id,measurements,measurement_confirmation)
        if p.action is Action.SLOTS:return p.spoken,self.lookup(center,day)
        if p.action is Action.BOOK:return p.spoken,self.confirm_dry_run(slot_confirmation)
        raise ValueError("unrecognized action")

class ConversationActions:
    """Glue for the isolated brain. Does not turn ASR/model intent into a write."""
    def __init__(self,brain,actions:ActionSession):
        if __package__:
            from .rose_advanced import Rehearsal
        else:
            from rose_advanced import Rehearsal
        if type(brain)is not Rehearsal or brain.typed_actions is not True or type(actions)is not ActionSession:
            raise ValueError("typed isolated conversation required")
        self.brain=brain;self.actions=actions;self.waiting=None;self.knowledge_key=None
    def turn(self,text,confidence=1.0):
        if __package__:
            from .rose_knowledge import permitted_faq_key
        else:
            from rose_knowledge import permitted_faq_key
        decision=self.brain.respond(text,confidence)
        self.knowledge_key=None
        if decision.ended:
            self.actions.stop();self.waiting=None
        else:
            self.waiting=decision.requested_action
            # A different question, new slot request, callback, or unsupported
            # matter cannot leave an old slot awaiting confirmation.
            if decision.intent not in {"permission","continue","clarify","confirmed_no_action"}:
                self.actions.invalidate_offer()
            self.knowledge_key=permitted_faq_key(decision,text)
        return decision
    def answer(self,reply:ApprovedReply,**fields):
        waiting=self.waiting
        self.waiting=None;self.knowledge_key=None
        p=parse_approved_reply(reply,self.actions.assistant)
        if p.action is Action.BOOK:
            raise ValueError("booking requires independently confirmed offer")
        return self.actions.dispatch(reply,requested_action=waiting,**fields)
    def answer_knowledge(self,snapshot):
        """Only the current typed nonmedical FAQ turn may read reviewed text."""
        if __package__:
            from .rose_knowledge import ReviewedKnowledgeSnapshot
        else:
            from rose_knowledge import ReviewedKnowledgeSnapshot
        key=self.knowledge_key
        self.knowledge_key=None
        if type(snapshot)is not ReviewedKnowledgeSnapshot or snapshot.assistant!=self.actions.assistant:
            raise ValueError("reviewed snapshot must match exact assistant")
        if key is None or self.brain.ended:return None
        reply=snapshot.approved_reply(key)
        if reply is None:return None
        return self.actions.dispatch(reply)
    def select_slot(self,slot:Slot)->Offer:
        return self.actions.offer(slot)
    def confirm_slot(self,reply:ApprovedReply,confirmation:SlotConfirmation):
        # A bare spoken yes cannot reach this typed same-offer confirmation path.
        if parse_approved_reply(reply,self.actions.assistant).action is not Action.BOOK:
            raise ValueError("explicit reviewed booking action required")
        return self.actions.dispatch(reply,requested_action=Action.BOOK,slot_confirmation=confirmation)
