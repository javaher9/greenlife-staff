"""Bounded ordinary conversation permission; never recording consent or external actions."""
import re
from rose_advanced import Rehearsal,norm,gate

MAX_INTRO_TURNS=3
_NEG=re.compile(r"(?:^|\s)(?:نه|خیر|نخیر|نمیخوام|نمی خوام|نمی تونم|نمیتونم|نمی توانم|ندارم|نداریم)(?:\s|$)")
_IDENT=re.compile(r"دوباره|مجدد|تکرار|از اول|(?:کی|چه کسی)\s+هست(?:ی|ین|ید)|صدات(?:ون)?\s+(?:نیومد|نمیاد|نرسید)|نشنید|کی صحبت می کن(?:ه|ید)|شما کی")
# Explicit, bounded phrases only. Context is a complete, fresh reply to the ordinary
# conversation invitation. A yes on another topic is not permission.
_LEAD=r"(?:بله|آره|اره|بلی|حتما|باشه)"
_AVAILABLE=r"(?:(?:الان|فعلا) )?(?:وقت|فرصت) دارم"
_INVITE=r"(?:بفرمایید|بفرما|بگید|بگو|بگین|صحبت کنید|صحبت کنین|در خدمتم)"
_AGREEMENT=re.compile(rf"(?:{_LEAD}|{_INVITE}|{_AVAILABLE}|{_LEAD} (?:{_AVAILABLE}(?: {_INVITE})?|{_INVITE}|اجازه می دم|اجازه میدم))")
def conversation_category(text,confidence):
    t=norm(re.sub(r"[.،؛؟!?:,;]+"," ",text))
    if gate(t)=="optout" or _NEG.search(t):return "explicit_negative"
    if _IDENT.search(t):return "identity"
    if not t:return "no_speech"
    if _AGREEMENT.fullmatch(t):return "agreement" if confidence>=.90 else "confidence_low"
    if confidence<.90:return "confidence_low"
    return "unclear"

class StrictIntro(Rehearsal):
    """Clarify twice when unclear; ordinary agreement is separate from recording."""
    def __init__(self,*a,**kw):
        super().__init__(*a,**kw);self.permission=False;self.repeats=0
    def respond(self,text,confidence=1.0):
        if self.ended:return self._reply("ended",None)
        if not self.permission:
            cat=conversation_category(text,confidence)
            if cat=="explicit_negative":
                self.ended=True;return self._reply("intro_declined","decline")
            if cat=="agreement":
                self.permission=True
                return super().respond("بله",confidence)
            if self.repeats<MAX_INTRO_TURNS-1:
                self.repeats+=1
                return self._reply("repeat_identity" if cat=="identity" else "repeat_permission",None)
            self.ended=True
            return self._reply("intro_declined","decline")
        return super().respond(text,confidence)
