# Phase two — response timing and voice pacing (draft, no live calls)

## Timing change
Move caller 8 kHz to 16 kHz interpolation out of the real-time callback into its
existing per-call worker. Replace the prior integer loop with strided arrays.
The resulting signed 16-bit samples are byte-for-byte identical to the prior
reference, including signed extrema and the last sample. No new dependency.
Consent/recording/listening thresholds, the 400 ms endpoint, finite-intent
policy, and explicit stop handling are unchanged by this timing change.

Local reproducible stress, a 12-second synthetic buffer completing, no
recognizer or model/inference, 15 repeats in each arm:
| Simulated concurrent calls | Previous callback median / p95 | Optimized callback median / p95 | Over 20 ms |
| --- | --- | --- | --- |
| 1 | 35.204 / 96.525 ms | 5.573 / 7.282 ms | 15/15 → 0/15 |
| 3 | 33.657 / 50.909 ms | 10.683 / 21.815 ms | 45/45 → 8/45 |

These are local scheduling observations, not a hard real-time guarantee.
Residual three-stream misses mean the performance gate is not proven under
production load. Do not trade away recipient consent or stop safety.

Actual Vosk synthetic 20 ms callback timing, run 51733579826 job 159927982577:
* 8 single-turn trials. Six deterministic reply/clarify routes: median 683.3
  ms from last VAD-voiced input to first reply fixture PCM; two confirmed
  "بله بفرمایید" replies began after 743.5 and 763.6 ms.
* Actual ASR median 298.3 ms; endpoint plus worker about 403 ms. Deterministic
  policy 0.1–2.2 ms, clip-fetch less than 0.02 ms. PCM-ready to callback output
  within 11.6 ms in these trials. Opening fixture callback median 0.1 ms,
  callback worst 1.674 ms.
* Two semantic requests with **deliberate mocked** 1.5 s model latency:
  median total 2230.4 ms. Actual clinic Qwen was not contacted; do not claim
  this number as real model timing. No real assistant audio was emitted.

112 isolated tests and 5 PostgreSQL calendar tests passed on timing code in
run 51733479330; 16 bridge/media tests passed locally.

## Voice pacing: text review only
Archived user-approved historical voices (November HTML and choices) were
decoded privately for review; they are not verified current Staff assets.
Yasmin/Ginger: 7.133 s at 8 kHz, pauses 0.29 and 0.54 s, onset ~0.00 s. Native
audio had no clipping; resampling close to 0 dBFS clipped one sample.
Camellia/Faye: 6.584 s, pauses 0.24 and 0.51 s, onset ~0.06 s at 8 kHz, no
clipped samples. Both have very little peak headroom at 8 kHz; review an
offline leveled candidate separately before approval. No audio transformed
or replaced in the saved bank; no speech-naturalness claim from waveform
metrics. Historical Yasmin sample used the spoken name Narges, so it should
not substitute for a corrected introduction. The actual Staff voice files
and a real listening review are not confirmed.

Shorter draft text introductions preserve the correct flower name, explicit
AI identity, Green Life, verified contact-event source and request permission.
Separate record and listen questions are unchanged. Estimated word-pace
budget only: Yasmin 9.52–10.15 s → 8.26–8.80 s; Camellia 9.79–10.48 s →
8.88–9.51 s. Seven profile tests passed, run 51733737513.
Historical Camellia was described as request follow-up; the existing draft's
completed_visit event still needs role reconciliation before release. This
change did not change the role/event or invent a visit.

No Sound generation tool was exposed; no new voice sample, synthesis or
unapproved replacement was made. The synthetic caller fixtures are not
assistant voice samples.

## Release status
Phase-one actual acoustic explicit-stop misses remain open. No public call,
recording/listening, deployment, or new sample user approval is claimed.
Supporting phase-one report: PHASE1_ACOUSTIC_REVIEW.md.
