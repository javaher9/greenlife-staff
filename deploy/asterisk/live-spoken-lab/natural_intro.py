"""Natural, bounded consent dialogue. Only in-memory audio; no dial/record/write."""
import re
from intro_policy import conversation_category
from rose_advanced import norm,gate

# Exactly these full utterances are affirmative invitations in this specific context.
# Never infer permission from a generic yes embedded in an unrelated sentence.
_ADD=re.compile(r"(?:(?:سلام|سلام علیکم) )?(?:(?:بله|آره|اره|بلی|حتما|باشه) )?(?:بگو ببینم|بگید ببینم|بفرمایید در خدمتم|بفرمایین|بفرمایین در خدمتم|خواهش می کنم بفرمایید|بفرما گوش می دم|بفرمایید گوش می دم|گوش می کنم|گوش می دم|بفرمایید بگید)")
_LINE=re.compile(r"(?:(?:الو|سلام)(?: (?:الو|سلام))*(?: صدای من رو دارید)?|صدای منو داری|صدامو داری|صدام رو داری|صدام میاد|صدای من میاد|صدام می شنوید|صدای منو می شنوید|صدام رو می شنوید)")
def natural_category(text,confidence):
    label=conversation_category(text,confidence)
    if label in {"explicit_negative","identity","no_speech"}:return label
    value=norm(re.sub(r"[.،؛؟!?:,;]+"," ",text))
    if _LINE.fullmatch(value):return "line_check"
    if _ADD.fullmatch(value):return "agreement" if confidence>=.90 else "confidence_low"
    return label

class Recovery:
    """Choose distinct, truthful prompts and bound repeated unanswered turns."""
    def __init__(self):self.index=0;self.used={"primary"};self.closed=False
    def next(self,early,fresh,state):
        if self.closed:return "decline"
        if "explicit_negative" in (early,fresh):
            self.closed=True;return "decline"
        if state=="fresh" and fresh=="agreement" and early!="identity":
            self.closed=True;return "grant"
        # A request for identity is the only reason to replay the full introduction.
        if self.index>=2:
            self.closed=True;return "decline"
        if "identity" in (early,fresh) and "identity" not in self.used:
            key="identity"
        elif early in {"agreement","line_check","unclear","confidence_low"} or fresh in {"line_check","unclear","confidence_low","overlap","incomplete"}:
            key="short" if "short" not in self.used else "clarify"
        else:
            key="clarify" if "clarify" not in self.used else "short"
            # Do not claim to have heard speech when two entire prompt windows were silent.
            if (early=="no_speech" and fresh=="no_speech" and "clarify" in self.used):
                self.closed=True;return "decline"
        if key in self.used:
            self.closed=True;return "decline"
        self.used.add(key);self.index+=1
        return key

def natural_introduction(pump,brain,asr,primary,repeat,*,media=None):
    # Lazy import keeps pure policy tests independent from telephony dependencies.
    if media is None:import faq_no_record_one_shot as media
    recovery=Recovery();prompt=primary
    rank={"explicit_negative":6,"identity":5,"agreement":4,"line_check":3,"confidence_low":2,"unclear":1,"no_speech":0}
    def classify(pcm):
        if not pcm:return ("",0.0,"no_speech")
        t,c=asr.transcribe(media.upsample(pcm));return t,c,natural_category(t,c)
    while True:
        started,early_pcm=media.play_prompt_capture(pump,prompt)
        et,ec,early=classify(early_pcm)
        if early=="explicit_negative":
            outcome="decline";fresh="not_requested";state="not_requested";ft="";fc=0.0
        else:
            fresh_pcm,state,tail=media.collect_fresh_complete(pump,started,3 if early in {"identity","agreement","line_check"} else 7)
            _,_,tc=classify(tail)
            if rank.get(tc,0)>rank.get(early,0):early=tc
            ft,fc,fresh=classify(fresh_pcm) if state=="fresh" else ("",0.0,state)
            outcome=recovery.next(early,fresh,state)
        early_pcm=b"";et=ft=""
        print("NATURAL_INTRO_STAGE="+str(recovery.index)+" early="+early+" fresh="+fresh+" result="+outcome,flush=True)
        if outcome=="grant":
            # Pass only explicitly recognized, complete fresh permission; never weaker/overlap agreement.
            return brain.respond("بله",max(fc,.90))
        if outcome=="decline":
            d=brain.respond("نه",0.0)
            media.play_complete(pump,brain.bank.pcm("decline"))
            return d
        brain.repeats+=1
        # Short invite says we heard the person: use only when speech was detected.
        # The clarification clip is a different short question, not the original greeting.
        prompt=primary if outcome=="identity" else repeat if outcome=="short" else brain.bank.pcm("clarify")
