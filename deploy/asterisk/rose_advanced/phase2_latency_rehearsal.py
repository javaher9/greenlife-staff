"""Safe phase-two timing of the real 20ms caller path, no SIP or patient data.

Actual Vosk decode of fixed eSpeak synthetic waveforms. The reply bank only
contains distinct fixture PCM. Model wait is a deliberately timed mock, not
a live Qwen latency measurement. Record/listen consent is not changed.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

from phase1_acoustic_rehearsal import CASES, FixtureBank, synth, profile
from rose_advanced import AudioRehearsal, Rehearsal, VoskInput
from rose_media_bridge import BotFrame, FRAME, ZERO, _voiced

class Timing:
    def __init__(self,asr):
        self.asr=asr
        self.turns=[]
        self.row=None
    def model(self,_):
        t=time.perf_counter()
        # Known mock delay to quantify the extra cost of a non-deterministic
        # policy route, never a claimed actual on-prem model response time.
        time.sleep(1.5)
        self.row["mock_model_ms"]=(time.perf_counter()-t)*1000
        return "unknown"
    def transcribe(self,pcm):
        self.row={"asr_started":time.perf_counter(),"mock_model_ms":0.0}
        self.turns.append(self.row)
        text,confidence=self.asr.transcribe(pcm)
        self.row["asr_done"]=time.perf_counter()
        self.row["asr_confidence"]=round(confidence,3)
        return text,confidence

class TimedBrain(Rehearsal):
    def __init__(self,timing):
        super().__init__(FixtureBank(),timing.model,training_review=True)
        self.timing=timing
    def respond(self,text,confidence=1.0):
        self.timing.row["policy_started"]=time.perf_counter()
        d=super().respond(text,confidence)
        self.timing.row["policy_done"]=time.perf_counter()
        self.timing.row["intent"]=d.intent
        self.timing.row["ended"]=d.ended
        return d

class TimedAudio(AudioRehearsal):
    def __init__(self,timing):
        super().__init__(TimedBrain(timing),timing)
        self.timing=timing
    def turn(self,pcm):
        d,out=super().turn(pcm)
        self.timing.row["pcm_ready"]=time.perf_counter()
        self.timing.row["reply_pcm_s"]=len(out)/16000.0
        return d,out

def measure(name,pcm,asr):
    timing=Timing(asr)
    opened=time.perf_counter()
    bot=BotFrame(TimedAudio(timing))
    first=bot(ZERO)
    opening_ms=(time.perf_counter()-opened)*1000
    assert first!=ZERO
    last_voice=None
    first_reply=None
    callback_ms=[]
    def frame(pcm):
        nonlocal last_voice,first_reply
        t=time.perf_counter()
        if _voiced(pcm):
            last_voice=t
        out=bot(pcm)
        elapsed=(time.perf_counter()-t)*1000
        callback_ms.append(elapsed)
        if out!=ZERO and first_reply is None:
            first_reply=time.perf_counter()
        time.sleep(max(0,.02-(time.perf_counter()-t)))
    try:
        for off in range(0,len(pcm),FRAME):
            frame(pcm[off:off+FRAME].ljust(FRAME,b"\0"))
        deadline=time.perf_counter()+8
        while first_reply is None and not bot.closed and time.perf_counter()<deadline:
            frame(ZERO)
        if first_reply is None or last_voice is None or not timing.turns:
            raise RuntimeError("No bounded fixture reply")
        if len(timing.turns)!=1 or timing.turns[0].get("pcm_ready") is None:
            # Do not claim a one-turn latency if ASR actually split the prompt.
            return {"fixture":name,"scope":"multi-turn/no single-turn latency claim",
                    "asr_turns":len(timing.turns),"opening_fixture_ms":round(opening_ms,3)}
        row=timing.turns[0]
        return {
            "fixture":name,
            "intent":row["intent"],
            "ended":row["ended"],
            "asr_confidence":row["asr_confidence"],
            "opening_fixture_ms":round(opening_ms,3),
            "last_voiced_to_asr_start_ms":round((row["asr_started"]-last_voice)*1000,1),
            "actual_asr_ms":round((row["asr_done"]-row["asr_started"])*1000,1),
            "policy_ms":round((row["policy_done"]-row["policy_started"])*1000,1),
            "mock_model_ms":round(row["mock_model_ms"],1),
            "clip_fetch_ms":round((row["pcm_ready"]-row["policy_done"])*1000,3),
            "pcm_ready_to_first_reply_ms":round((first_reply-row["pcm_ready"])*1000,1),
            "last_voiced_to_first_reply_ms":round((first_reply-last_voice)*1000,1),
            "reply_fixture_pcm_s":row["reply_pcm_s"],
            "callback_p95_ms":round(sorted(callback_ms)[int(.95*(len(callback_ms)-1))],3),
            "callback_max_ms":round(max(callback_ms),3),
        }
    finally:
        bot.close()

def main():
    p=argparse.ArgumentParser();p.add_argument("--model",type=Path,required=True)
    asr=VoskInput(p.parse_args().model)
    # Repeated "hello" and exact affirmative after the Phase 1 onset fix.
    # "yes_availability" can legitimately clarify if decoded unclearly.
    # Unknown phrase exercises a mocked semantic classification delay.
    selected={"hello","yes_formal","yes_availability","yes_colloquial"}
    rows=[]
    for ident,native,latin,speed,version,_ in CASES:
        if ident not in selected:
            continue
        pcm=profile(synth(native,latin,speed),version)
        for repeat in range(2):
            row=measure(ident,pcm,asr);row["repeat"]=repeat+1
            rows.append(row);print(json.dumps(row,ensure_ascii=False),flush=True)
    verified=[r for r in rows if "last_voiced_to_first_reply_ms" in r]
    if not verified:
        raise RuntimeError("No single-turn timings")
    deterministic=[r for r in verified if not r["mock_model_ms"]]
    mock=[r for r in verified if r["mock_model_ms"]]
    med=lambda rr,k:round(statistics.median(r[k] for r in rr),1) if rr else None
    print(json.dumps({"scope":"synthetic fixture playback, actual Vosk, mocked semantic inference",
                      "single_turn_trials":len(verified),
                      "deterministic_count":len(deterministic),
                      "deterministic_median_ms":med(deterministic,"last_voiced_to_first_reply_ms"),
                      "actual_asr_median_ms":med(verified,"actual_asr_ms"),
                      "mock_model_count":len(mock),
                      "mock_model_median_ms":med(mock,"last_voiced_to_first_reply_ms"),
                      "opening_fixture_median_ms":med(verified,"opening_fixture_ms"),
                      "callback_worst_ms":max(r["callback_max_ms"] for r in verified)},ensure_ascii=False),flush=True)
    print("PHASE2_SYNTHETIC_REALTIME_TIMING_MEASURED")
if __name__=="__main__":
    main()
