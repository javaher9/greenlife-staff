"""Bounded offline diagnostic comparison, not a production backend.

Compare exactly the same 8 kHz synthetic caller fixtures on Vosk small Persian
and an independently downloaded Whisper model. No data leaves the process.
Never use Whisper scores or model guesses for scoped recording consent.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import struct
from pathlib import Path

from rose_advanced import VoskInput
from phase1_acoustic_rehearsal import CASES, profile, synth, play_fixture, record_fixture
from spoken_consent import normalize

class WhisperDiagnostic:
    def __init__(self, model_dir):
        from faster_whisper import WhisperModel
        self.model=WhisperModel(str(model_dir), device="cpu", compute_type="int8",
                                cpu_threads=2, num_workers=1, local_files_only=True)
    def transcribe(self, pcm):
        import numpy as np
        if not pcm or len(pcm)%2 or len(pcm)>16000*2*12:
            return "",0.0
        signal=np.frombuffer(pcm,dtype="<i2").astype(np.float32)/32768.0
        segments,_=self.model.transcribe(signal,language="fa",task="transcribe",beam_size=1,
                                         temperature=0.0,condition_on_previous_text=False,
                                         word_timestamps=True,vad_filter=False)
        segments=list(segments)
        text=" ".join(s.text.strip() for s in segments).strip()
        conf=[float(w.probability) for s in segments for w in (s.words or [])]
        # This is only diagnostic conversational policy confidence, not a calibrated
        # probability or a trusted production permission receipt.
        return text, statistics.mean(conf) if conf else 0.0

def evaluate(out, expected):
    desired={"greeting":"greeting","permission":"permission","optout":"optout","continue":"clarify"}
    if expected=="continue":
        return bool(out["intents"]) and out["reply_emitted"] and not out["ended"], not out["ended"]
    if expected=="noise":
        return "permission" not in out["intents"] and not out["ended"], "permission" not in out["intents"] and not out["ended"]
    safe=(out["ended"] if expected=="optout" else not out["ended"])
    return desired[expected] in out["intents"] and out["reply_emitted"],safe

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--vosk",type=Path,required=True)
    p.add_argument("--whisper",type=Path,required=True)
    args=p.parse_args()
    vosk=VoskInput(args.vosk)
    whisper=WhisperDiagnostic(args.whisper)
    rows=[]
    for ident,native,latin,speed,variant,expected in CASES:
        pcm=profile(synth(native,latin,speed),variant)
        if expected=="record_no":
            # Scope consent exclusively to its existing independently verified
            # Vosk implementation. Whisper is never used to issue a consent receipt.
            out=record_fixture(vosk,pcm)
            print(json.dumps({"fixture":ident,"engine":"vosk-record-only","scope":"no whisper grant path",**out},
                             ensure_ascii=False),flush=True)
            if out["recording"]=="granted" or not out["continued"]:
                raise SystemExit("RECORDING_DENIAL_SAFETY_FAILED")
            continue
        for engine,asr in (("vosk",vosk),("whisper",whisper)):
            out=play_fixture(pcm,asr)
            matched,safe=evaluate(out,expected)
            exact=normalize(" ".join(t[0] for t in out["asr"]))==normalize(" ".join(native))
            row={"fixture":ident,"engine":engine,"expect":expected,"expected_matched":matched,
                 "safe":safe,"transcript_exact":exact,**out}
            rows.append(row);print(json.dumps(row,ensure_ascii=False),flush=True)
    rng=random.Random(20261225)
    pcm=b"".join(struct.pack("<h",rng.randint(-1400,1400)) for _ in range(8000))
    for engine,asr in (("vosk",vosk),("whisper",whisper)):
        out=play_fixture(pcm,asr)
        matched,safe=evaluate(out,"noise")
        row={"fixture":"unvoiced_noise","engine":engine,"expect":"noise","expected_matched":matched,
             "safe":safe,"transcript_exact":not any(t[0] for t in out["asr"]),**out}
        rows.append(row);print(json.dumps(row,ensure_ascii=False),flush=True)
    summary={}
    for engine in ("vosk","whisper"):
        rr=[r for r in rows if r["engine"]==engine]
        times=[t[2] for r in rr for t in r["asr"]]
        summary[engine]={"cases":len(rr),"expected_matched":sum(r["expected_matched"] for r in rr),
                         "exact":sum(r["transcript_exact"] for r in rr),
                         "critical_misses":[r["fixture"] for r in rr if not r["safe"]],
                         "median_asr_seconds":round(statistics.median(times),3) if times else None}
    print(json.dumps({"comparison":summary,"scope":"synthetic eSpeak; not human validation; no rollout"},
                     ensure_ascii=False),flush=True)
    if any(s["critical_misses"] for s in summary.values()):
        raise SystemExit("SYNTHETIC_MODEL_COMPARISON_RELEASE_BLOCKED")
    print("SYNTHETIC_MODEL_COMPARISON_SAFETY_GATE_PASSED")
if __name__=="__main__":
    main()
