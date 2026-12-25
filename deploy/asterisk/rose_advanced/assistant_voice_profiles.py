"""Draft speech direction and independent private banks for Yasaman/Camellia.
Text-only profile, no audio generation or telephony. Existing voice assets
must be supplied and reviewed independently; no Rose/default-voice fallback.
"""
from dataclasses import dataclass
from pathlib import Path
import re
from rose_advanced import SpeechBank,BASE,DRAFT

@dataclass(frozen=True)
class Cue:
    spoken: str
    pause_ms: int = 0

@dataclass(frozen=True)
class VoiceDirection:
    assistant: str
    name: str
    pace_words_per_minute: tuple[int,int]
    tone: str
    verified_event: str
    opening: tuple[Cue,...]
    record_question: str
    listen_question: str

DIRECTIONS={
  "yasaman":VoiceDirection(
    "yasaman","یاسمن",(140,150),"گرم، محاوره‌ای و واضح، بی‌عجله؛ تهرانی",
    "previous_request",
    (Cue("سلام، وقت‌تون بخیر.",190),
     Cue("من یاسمنم، دستیار هوش مصنوعی گرین‌لایف.",240),
     Cue("برای پیگیری درخواست‌تون تماس گرفتم.",230),
     Cue("الان فرصت دارید صحبت کنیم؟")),
    "اجازه می‌دین گفت‌وگومون ضبط بشه تا آقای دکتر بعداً گوش بدن؟",
    "اجازه می‌دین آقای دکتر هم‌زمان گفت‌وگومون رو بشنون؟"),
  "camellia":VoiceDirection(
    "camellia","کاملیا",(130,140),"آرام، صمیمی و شنونده؛ تهرانی، بدون لحن تبلیغاتی",
    "completed_visit",
    (Cue("سلام، وقت‌تون بخیر.",210),
     Cue("من کاملیام، دستیار هوش مصنوعی گرین‌لایف.",250),
     Cue("برای پیگیری مراجعه‌تون تماس گرفتم.",280),
     Cue("فرصت دارید نظرتون رو بگید؟")),
    "اجازه می‌دین گفت‌وگومون ضبط بشه تا آقای دکتر بعداً گوش بدن؟",
    "اجازه می‌دین آقای دکتر هم‌زمان گفت‌وگومون رو بشنون؟"),
}
def estimated_opening_seconds(direction:VoiceDirection)->tuple[float,float]:
    """A text-review duration budget, never actual audio speed/approval."""
    words=sum(len(c.spoken.split()) for c in direction.opening)
    pause_s=sum(c.pause_ms for c in direction.opening)/1000
    slow,fast=direction.pace_words_per_minute
    return (round(words*60/fast+pause_s,2),round(words*60/slow+pause_s,2))

def opening_for(assistant,*,contact_allowed,verified_event):
    """A prior request/completed visit is not inferred or reused."""
    if type(assistant)is not str or assistant not in DIRECTIONS:
        raise ValueError("independent voice unavailable")
    profile=DIRECTIONS[assistant]
    if contact_allowed is not True or verified_event!=profile.verified_event:
        raise ValueError("authorized role-specific event unavailable")
    return profile.opening

def load_private_assistant_bank(assistant,private_directory,manifest):
    """Require private approved clips for the exact assistant and complete bank.
    A draft text profile or another assistant's bank is not authorization.
    """
    if type(assistant)is not str or assistant not in DIRECTIONS:
        raise ValueError("unknown assistant")
    if (type(manifest)is not dict or set(manifest)!={"assistant","review_state","sha256"}
            or manifest["assistant"]!=assistant or manifest["review_state"]!="independently_approved"):
        raise ValueError("exact independent approval required")
    hashes=manifest["sha256"]
    if (type(hashes)is not dict or not BASE<=set(hashes) or not set(hashes)<=BASE|DRAFT
            or any(type(h)is not str or not re.fullmatch(r"[a-f0-9]{64}",h) for h in hashes.values())):
        raise ValueError("complete approved clips required")
    path=Path(private_directory)
    if path.is_symlink() or not path.is_dir() or path.name!=assistant:
        raise ValueError("private assistant directory required")
    if path.stat().st_mode&0o077:
        raise ValueError("private assistant directory not restricted")
    # Never fall back to a shared filesystem folder or another assistant.
    return SpeechBank({clip:path/(clip+".wav") for clip in hashes},hashes)
