# Phase one — Persian listening evidence, draft only

## Scope
Only fixed fictional Persian phrases synthesized with eSpeak NG on disposable
GitHub-hosted CI. No human/patient recordings, no SIP calls, no clinic runner,
no raw recordings in GitHub, no newly generated assistant voice, no merge or
deployment. The response bytes are synthetic clip identifiers, not voice quality.
The model benchmark cannot establish performance on human Persian speech.

## Verified changes
* Preserve the caller-only 100 ms of low-energy PCM immediately before the
  existing VAD onset threshold. This does not add any recording grant or archival
  behavior; it is bounded transient ASR input.
* During a slow recognition/reply, retain two rapid subsequent turns in the
  same bounded 12-second deferred speech buffer. A genuine overflow still
  terminates safely instead of dropping a possible opt-out.
* Unknown first speech does not advance past introduction. The next clear
  affirmative is still evaluated as ordinary conversation permission. Exact
  "تماس رو قطع نکنید" and disconnection questions do not become a hangup;
  mixed explicit refusal and real stop phrases retain priority. These are
  deterministic text safeguards, not corrections of arbitrary acoustic errors.

## Acoustic evidence
Baseline paced test run 51732179127: 13 synthetic cases; 5 expected outcomes,
11/13 safe, 2 explicit-stop misses. With onset preservation (run 51732356596):
6 expected outcomes, 11/13 safe; both explicit-stop misses remained. Exact
same "بله بفرمایید" fixture changed from incorrect "بله به امنایی" and
clarification to correctly recognized "بله بفرمایید" (mean 0.788) and
permission/introduction reply; no hangup. This is an actual acoustic improvement
for this specific fixture. The single-case score is not a calibrated consent
probability. One ambiguity row was intentionally reported as no permission,
not counted as an exact refusal. Never force a yes grammar.

Independent comparison, same 12 ordinary/noise PCM fixtures
(run 51732601261, job 159924862894):
| Backend | Target behavior | Exact normalized transcript (includes noise) | Median ASR sec | Critical misses |
| --- | ---: | ---: | ---: | --- |
| Vosk small-fa-0.42 | 7/12 | 3/12 | 0.378 | stop-contact, explicit-stop |
| Faster Whisper base CPU int8 | 2/12 | 1/12 | 0.768 | stop-contact, explicit-stop |

Vosk's two separately scoped recording denial/ambiguity fixtures remained
ungranted and ordinary dialogue continued. Whisper was a diagnostic ordinary
ASR only, never allowed to create a recording/listening consent receipt.
Synthetic noise produced no positive permission for either backend.
Do not replace Vosk with Whisper-base from this evaluation.

Core regression at 12be857: 107 isolated tests and 5 isolated PostgreSQL
calendar tests passed (run 51732363841); 14 bridge/recording tests passed locally.
The later deterministic dialog regression passes 31 tests locally.
Real consent still requires a separately witnessed disclosure, trusted identity
of the remote speaker/leg and every scoped ASR word confidence >= 0.90 as before.

## Release gate — BLOCKED
Both backends failed to recognize explicit stop speech in this deliberately
artificial eSpeak benchmark. Do not start any public call queue, real
recording/listening, or production media deployment based on these results.
First gather a small consented, nonpatient, fully fictional utterance corpus
from intended test speakers, including Tehran Persian colloquialisms, quiet
speech, restarts, interruptions, G.711 compression, explicit stop, refusal
and negation. Store it privately with a narrow retention/withdrawal policy;
never copy patient recordings or use raw conversations as training data.
Evaluate exact stop and scoped-consent safety and latency on held-out examples;
larger offline model comparisons are candidates, not permission to deploy.
Only after trusted remote-control identity, real phone audio, human approval
and secure Staff integration are verified may a separately authorized
controlled pilot be considered.
