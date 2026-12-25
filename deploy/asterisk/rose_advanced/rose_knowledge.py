"""Version-tolerant, isolated read-only adapter for Staff's reviewed FAQ API.

No network, model generation, raw transcript persistence, doctor advice, action
execution or patient data. A future controller must authenticate the existing
knowledge-read endpoint separately and verify the approved snapshot; this
module accepts only an explicitly isolated fixture payload to test that shape.
"""
from __future__ import annotations
from enum import Enum
import datetime as dt
import re
if __package__:
    from .rose_actions import ApprovedReply, parse_approved_reply, FAQ_ASSISTANTS
else:
    from rose_actions import ApprovedReply, parse_approved_reply, FAQ_ASSISTANTS

class FaqKey(str,Enum):
    SERVICES="services"
    COST="cost"
    COST_INCLUDES="cost_includes"
    INSTALLMENT="installment"
    PARKING="parking"
    HOURS="hours"
    LOCATION="location"

def canonical(s):
    if type(s)is not str:return ""
    text=s.translate(str.maketrans("يك","یک")).replace("\u200c"," ").replace("\u200f"," ")
    text=re.sub(r"[\u064b-\u065f\u0670\u0640]","",text)
    return " ".join(re.sub(r"[،,.؟?!؛:]+"," ",text).split()).strip()

# Fixed generalized business FAQs only. Never build a database query from
# arbitrary caller text, model output or the contents of a medical chart.
_ALIASES={
    FaqKey.SERVICES:("چه خدماتی دارید؟","چه خدماتی ارائه می دهید؟","گرین لایف چه خدماتی دارد؟","چه امکاناتی دارید؟"),
    FaqKey.COST:("هزینه خدمات چقدر است؟","هزینه چقدر است؟","قیمت چقدر است؟","هزینه لاغری چقدر است؟","قیمت لاغری چقدر است؟"),
    FaqKey.COST_INCLUDES:("هزینه شامل چه خدماتی است؟","پکیج شامل چه خدماتی است؟"),
    FaqKey.INSTALLMENT:("شرایط پرداخت اقساطی چیست؟","آیا امکان پرداخت اقساطی وجود دارد؟","آیا پرداخت اقساطی دارید؟"),
    FaqKey.PARKING:("آیا مجموعه پارکینگ دارد؟","پارکینگ دارید؟"),
    FaqKey.HOURS:("ساعت کاری مجموعه چه زمانی است؟","ساعت کاری مجموعه چیست؟"),
    FaqKey.LOCATION:("آدرس مجموعه کجاست؟","شعب مجموعه کجا هستند؟","آدرس شعبه کجاست؟"),
}
_KEY_BY_QUESTION={canonical(q):key for key,questions in _ALIASES.items() for q in questions}
_SHARED=("all","rose-davoodi","rose","davoodi")
# A reviewed business reply can still contain an unsafe clinical instruction;
# defer it rather than mechanically reading a drug dose or guarantee aloud.
_UNSAFE_ANSWER=re.compile(r"(?:\bدوز\b|میلی\s*گرم|mg\b|تزریق\s*کن|مصرف\s*کن|تشخیص\s*قطعی|تضمین\s*(?:می\s*کنیم|قطعی)|صددرصد\s*تضمین)",re.I)

def permitted_faq_key(decision,text):
    """Only a current, nonmedical, nonprivate conversation turn can select an FAQ."""
    if getattr(decision,"ended",True) or getattr(decision,"requested_action",None) is not None:
        return None
    intent=getattr(decision,"intent",None)
    if intent in {"privacy","medical","private_input","optout","decline","limit","silence_limit"}:
        return None
    if __package__:
        from .rose_advanced import gate, norm, unknown_signal
    else:
        from rose_advanced import gate, norm, unknown_signal
    # Exact general aliases, compatible with the intent. No arbitrary row ID.
    normalized=canonical(text)
    exact=_KEY_BY_QUESTION.get(normalized)
    if exact is not None and intent in {"unknown","services","cost","cost_includes","location","installment"}:
        return exact
    # Price and location must be supported by a deterministic cue, not a model guess.
    deterministic=gate(norm(text))
    for label,key in (("cost",FaqKey.COST),("cost_includes",FaqKey.COST_INCLUDES),("location",FaqKey.LOCATION)):
        if intent==label and deterministic==label:
            return key
    # A generalized known FAQ key is derived in memory from a nonprivate turn;
    # this read does not depend on permission to learn or retain the question.
    if intent in {"unknown","installment"}:
        generic=unknown_signal(norm(text))
        return _KEY_BY_QUESTION.get(canonical(generic)) if generic else None
    return None

class ReviewedKnowledgeSnapshot:
    """Parse the existing Staff knowledge endpoint shape in isolation.

    Main currently groups Rose/Davoodi knowledge (rose-davoodi plus legacy
    member scopes); the older stacked draft endpoint reads only all + own
    scope. Both response formats share the fields below. Missing entries
    are never invented and conflicting duplicate answers fail closed.
    """
    def __init__(self,assistant,payload,*,mode):
        if type(assistant)is not str or assistant not in FAQ_ASSISTANTS or mode!="isolated_rehearsal":
            raise ValueError("typed isolated knowledge scope required")
        if type(payload)is not dict or set(payload)!={"ok","items"} or payload["ok"] is not True:
            raise ValueError("successful reviewed Staff fixture required")
        rows=payload["items"]
        if type(rows)is not list or len(rows)>300:
            raise ValueError("invalid bounded Staff knowledge items")
        self.assistant=assistant
        answers={}
        allowed_scopes=_SHARED if assistant in {"rose","davoodi"} else ("all",assistant)
        for row in rows:
            if type(row)is not dict or set(row)!={"question","answer","assistant","updated_at"}:
                raise ValueError("unexpected knowledge schema")
            q,a,scope,stamp=(row[k] for k in ("question","answer","assistant","updated_at"))
            if type(q)is not str or not 1<=len(q)<=220 or type(a)is not str or len(a)>2400 or type(scope)is not str or scope not in allowed_scopes:
                raise ValueError("invalid or unauthorized knowledge item")
            if type(stamp)is not str or len(stamp)>64:
                raise ValueError("invalid knowledge version timestamp")
            try:dt.datetime.fromisoformat(stamp.replace("Z","+00:00"))
            except ValueError as exc:raise ValueError("invalid knowledge version timestamp") from exc
            key=_KEY_BY_QUESTION.get(canonical(q))
            if key is None:continue
            if not a.strip():continue
            # No action metadata is present in the read endpoint: brackets are
            # ordinary human annotations, and machine action directives reject.
            try:parsed=parse_approved_reply(ApprovedReply(assistant,a,True),assistant)
            except ValueError:
                answers.setdefault(key,set()).add(None)
                continue
            if parsed.action is not None or _UNSAFE_ANSWER.search(parsed.spoken):
                answers.setdefault(key,set()).add(None)
                continue
            answers.setdefault(key,set()).add(parsed.spoken)
        # Multiple distinct reviewed answers need owner clarification, not a
        # guessed precedence rule. Retain only the exact resolved business replies.
        self._answers={key:next(iter(values)) for key,values in answers.items()
                       if len(values)==1 and None not in values}

    def approved_reply(self,key):
        if not isinstance(key,FaqKey):
            raise ValueError("typed FAQ selection required")
        spoken=self._answers.get(key)
        return None if spoken is None else ApprovedReply(self.assistant,spoken,True)

class ReadOnlyFaqConversation:
    """General business FAQ only for any of the four assistant identities.

    Uses an isolated non-action Rehearsal. No scheduling, BMI, model-written
    reply, learning or transport. An approved exact current-turn reply may be
    used once; stale/cross-assistant snapshots and actions fail closed.
    """
    def __init__(self,assistant,brain):
        if __package__:
            from .rose_advanced import Rehearsal
        else:
            from rose_advanced import Rehearsal
        if assistant not in FAQ_ASSISTANTS or type(brain)is not Rehearsal or brain.typed_actions is not False:
            raise ValueError("read-only FAQ conversation required")
        self.assistant=assistant;self.brain=brain;self._pending=None
    def turn(self,text,confidence=1.0):
        d=self.brain.respond(text,confidence)
        self._pending=permitted_faq_key(d,text)
        return d
    def answer(self,snapshot):
        key=self._pending;self._pending=None
        if type(snapshot)is not ReviewedKnowledgeSnapshot or snapshot.assistant!=self.assistant:
            raise ValueError("exact reviewed assistant snapshot required")
        if key is None or self.brain.ended:return None
        reply=snapshot.approved_reply(key)
        if reply is None:return None
        parsed=parse_approved_reply(reply,self.assistant)
        return parsed.spoken if parsed.action is None else None
