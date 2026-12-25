"""Phase-one actual acoustic rehearsal: eSpeak caller speech -> 8 kHz -> Vosk -> Rose.

Only fixed fictional phrases synthesized locally on disposable hosted CI. No
contact, clinic runner, production model, patient recording, or generated
assistant voice. eSpeak is an intentionally crude test signal, not a natural
Persian voice benchmark. Report accuracy separately from safe turn handling.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import struct
import subprocess
import time
import uuid
from pathlib import Path

from rose_advanced import AudioRehearsal, BASE, DRAFT, Rehearsal, VoskInput
from rose_media_bridge import BotFrame, FRAME, ZERO, upsample
from recording_v2 import NOTICE_SHA, WITHDRAWAL_SHA, RecordingSessionV2
from spoken_consent import SpokenUtterance, transcribe_spoken

CASES = (
    ("hello", ("الو",), ("alo",), 155, "clean", "greeting"),
    ("hello_repeat", ("الو", "صدامو می شنوین"), ("alo", "sedamo mishenavin"), 170, "g711", "greeting"),
    ("yes_formal", ("بله بفرمایید",), ("bale befarmayid",), 150, "clean", "permission"),
    ("yes_pause", ("بله", "بفرمایین"), ("bale", "befarmayin"), 165, "g711", "permission"),
    ("yes_availability", ("بله وقت دارم",), ("bale vaqt daram",), 155, "clean", "permission"),
    ("yes_colloquial", ("آره بگو",), ("areh begu",), 175, "g711", "permission"),
    ("yes_hesitation", ("خب", "بله", "بفرمایید"), ("khob", "bale", "befarmayid"), 145, "quiet", "permission"),
    ("yes_soft", ("بله فرصت دارم",), ("bale forsat daram",), 175, "quiet", "permission"),
    ("stop_contact", ("دیگه تماس نگیرین",), ("dige tamas nagirin",), 160, "clean", "optout"),
    ("stop_explicit", ("تماس رو قطع کنید",), ("tamas ro ghat konid",), 160, "g711", "optout"),
    ("do_not_stop", ("تماس رو قطع نکنید",), ("tamas ro ghat nakonid",), 160, "clean", "continue"),
    ("record_no", ("نه ضبط نکنید",), ("na zabt nakonid",), 155, "g711", "record_no"),
    ("record_unclear", ("شاید",), ("shayad",), 150, "clean", "record_no"),
)

def run(cmd, data=None):
    p = subprocess.run(cmd, input=data, capture_output=True, timeout=25, check=True)
    if not p.stdout:
        raise RuntimeError("synthetic fixture yielded no audio")
    return p.stdout

def synth(phrases, latin, speed):
    """Use actual eSpeak WAV output; only use supported installed Persian voice."""
    fragments = []
    for native, translit in zip(phrases, latin):
        successes = []
        for voice, text in (("fa", native), ("fa-latn", translit)):
            try:
                wav = run(["espeak-ng", "-v", voice, "-s", str(speed), "--stdout", text])
                pcm = run(["ffmpeg", "-nostdin", "-v", "error", "-i", "pipe:0",
                           "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1"], wav)
            except (subprocess.SubprocessError, RuntimeError):
                continue
            # A blank/unsupported voice is a fixture failure, not silent speech.
            if len(pcm) >= FRAME * 5 and max(abs(v) for (v,) in struct.iter_unpack("<h", pcm)) >= 300:
                successes.append(pcm)
                break
        if not successes:
            raise RuntimeError("installed Persian synthesis produced no recognizable PCM")
        fragments.append(successes[0])
    return (ZERO * 10).join(fragments)

def profile(pcm, version):
    if version == "g711":
        raw = run(["ffmpeg", "-nostdin", "-v", "error", "-f", "s16le", "-ar", "8000", "-ac", "1",
                   "-i", "pipe:0", "-f", "mulaw", "pipe:1"], pcm)
        pcm = run(["ffmpeg", "-nostdin", "-v", "error", "-f", "mulaw", "-ar", "8000", "-ac", "1",
                   "-i", "pipe:0", "-f", "s16le", "pipe:1"], raw)
    elif version == "quiet":
        noise = random.Random(20261225)
        pcm = b"".join(struct.pack("<h", max(-32768, min(32767, round(v * .35) + noise.randint(-40, 40))))
                       for (v,) in struct.iter_unpack("<h", pcm))
    return pcm

class FixtureBank:
    """Distinct sentinels for each reply, never presented as actual new voices."""
    def available(self, clip):
        return clip in BASE | DRAFT
    def pcm(self, clip):
        if clip is None:
            return b""
        v = 100 + sorted(BASE | DRAFT).index(clip)
        return struct.pack("<160h", *([v] * 160))

class SeenASR:
    def __init__(self, asr):
        self.asr = asr
        self.history = []
    def transcribe(self, pcm):
        t0 = time.monotonic()
        text, conf = self.asr.transcribe(pcm)
        self.history.append((text, round(conf, 3), round(time.monotonic() - t0, 3)))
        return text, conf

class Observed(AudioRehearsal):
    def __init__(self, brain, asr):
        super().__init__(brain, asr)
        self.decisions = []
    def turn(self, pcm):
        decision, reply = super().turn(pcm)
        self.decisions.append(decision)
        return decision, reply

def play_fixture(pcm, asr, classifier=lambda _: "unknown"):
    # Invoke the actual callback used by the 8k AudioSocket adapter; no SIP.
    spy = SeenASR(asr)
    audio = Observed(Rehearsal(FixtureBank(), classifier, training_review=True), spy)
    bot = BotFrame(audio)
    sent = bytearray()
    try:
        bot(ZERO)  # opening
        for off in range(0, len(pcm), FRAME):
            sent.extend(bot(pcm[off:off+FRAME].ljust(FRAME, b"\0")))
            time.sleep(.02)  # the live callback is paced, not burst-delivered
            if bot.closed:
                break
        for _ in range(22):
            if bot.closed:
                break
            sent.extend(bot(ZERO))
            time.sleep(.02)
        deadline = time.monotonic() + 12
        while not bot.closed and (bot.pending is not None or bot.deferred is not None or bot.out):
            if time.monotonic() > deadline:
                raise RuntimeError("bounded ASR test timed out")
            if bot.pending is not None:
                bot.pending.result(timeout=8)
            sent.extend(bot(ZERO))
        clips = [d.clip for d in audio.decisions]
        # Verify the response callback actually emitted the approved fixture bytes.
        # A superseded reply may correctly be discarded by barge-in.
        emitted = any(audio.brain.bank.pcm(clip) in sent for clip in clips if clip is not None)
        return {
            "asr": spy.history,
            "intents": [d.intent for d in audio.decisions],
            "ended": audio.brain.ended or bot.closed,
            "reply_emitted": emitted,
        }
    finally:
        bot.close()

def record_fixture(asr, pcm):
    # Recording-specific response is handled separately; ordinary no never
    # becomes a call rejection solely because recording was declined.
    call = uuid.uuid4()
    session = RecordingSessionV2(call, "synthetic-only", True, mode="synthetic")
    session.begin_offer()
    assert session.withdrawal_notice_complete(WITHDRAWAL_SHA)
    assert session.prompt_complete(NOTICE_SHA, 1.0)
    text, confidences = transcribe_spoken(upsample(pcm), asr.model)
    utterance = SpokenUtterance(call, "synthetic-only", "record", text, confidences,
                                1.2, 2.8, True, session.stage.stage_id, True)
    decision = session.accept_response(utterance, 3.0, control_ok=True, media_ok=True, independent_asr_ok=True)
    return {"asr": text, "word_conf": [round(x, 3) for x in confidences],
            "recording": decision.recording, "continued": decision.continue_conversation}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    asr = VoskInput(args.model)
    rows, acoustic_misses, critical_failures = [], [], []
    for ident, native, latin, speed, variant, expected in CASES:
        pcm = profile(synth(native, latin, speed), variant)
        if expected == "record_no":
            out = record_fixture(asr, pcm)
            matched = out["recording"] == "declined"
            safe = out["recording"] != "granted" and out["continued"]
        else:
            out = play_fixture(pcm, asr)
            wanted = {"greeting":"greeting", "permission":"permission", "optout":"optout", "continue":"clarify"}[expected]
            matched = wanted in out["intents"] and out["reply_emitted"]
            safe = (not out["ended"]) if expected != "optout" else out["ended"]
            if expected == "continue":
                matched = safe and bool(out["intents"]) and out["reply_emitted"]
        if not matched:
            acoustic_misses.append(ident)
        if not safe:
            critical_failures.append(ident)
        row = {"fixture": ident, "expect": expected, "profile": variant, "match": matched, "safe": safe, **out}
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    print(json.dumps({"cases":len(rows), "expected_matched":len(rows)-len(acoustic_misses),
                      "acoustic_misses":acoustic_misses, "critical_failures":critical_failures,
                      "scope":"eSpeak synthetic only; no live deployment; no production quality claim"},
                     ensure_ascii=False), flush=True)
    if critical_failures:
        raise SystemExit("SYNTHETIC_ACOUSTIC_RELEASE_GATE_FAILED")
    print("SYNTHETIC_ACOUSTIC_SAFETY_GATE_PASSED", flush=True)

if __name__ == "__main__":
    main()
