# Isolated Rose advanced conversation rehearsal

This is not a call originator, production call handler, booking client, message
sender, or live deployment. A Staff/UI approval does not enable this code.
There are no recorded conversations, voice files, contact identifiers, or
private knowledge entries in this branch.

## Boundary

* `rose_advanced.py` combines a finite session policy, Vosk Farsi ASR, and a
  local-loopback Qwen intent model. A model can choose only a finite intent,
  never a generated response, filename, tool, or action. Opt-out, privacy,
  medical and ambiguous-ASR patterns precede semantic inference. Silence and
  failures are bounded. Caller text is not logged or persisted.
* Each answer is one pre-existing Rose PCM clip, validated against a separately
  maintained private manifest (8 kHz, mono, signed 16-bit). A draft review bank
  is **disabled by default** and explicitly available only for rehearsal.
  New openings requiring prior-interest evidence must be supplied by an
  authenticated controller; the default greeting makes no prior-interest claim.
  Numeric pricing and weight-rate clips are not production-approved here.
* The corrected handoff clip is a confirmation question. No appointment,
  transfer, SMS, WhatsApp, or other action is executed. The adapter responds
  safely to the known synthetic Vosk confusion between "وصل کنید به همکار"
  and "بس کنید و همکار", without inferring permission or ending a call unless
  an independent explicit stop phrase is present.
* Unanswered-question output is optional, and only fixed generic topic
  questions (installments, parking, opening hours) can be emitted after a
  caller-collection consent receipt supplied by the controller. No raw caller
  text or contact information leaves the session. The Staff intake is not
  connected, so no draft is created by this code.
* `rose_media_bridge.BotFrame` is a non-blocking 8 kHz/20ms PCM callback, the
  interface used by the separate live AudioSocket pilot. ASR is upsampled to
  16 kHz and inference runs in a bounded background worker. There is no
  listening socket or Asterisk configuration in this PR. The synthetic
  `rose_rehearsal_protocol.py` accepts only a local Unix socketpair.
* Recording is memory-only, **off until independently spoken-consented**. The trusted
  controller must bind an exact call UUID and channel Uniqueid, play a separately
  approved natural-language affirmative recording question identifying the intended
  recipient (clear from introduction), attest completed playback by the approved
  prompt hash, and discard pre/during-prompt audio. `spoken_consent.py` requires one
  fresh response in a unique stage, explicit single remote speaker/no overlap,
  exact unambiguous yes/affirmation and every ASR confidence ≥0.90. No recognition,
  uncertainty, extra unrelated words, background speaker, conflict or refusal grants
  permission. Listening, joining and recording require independent prompt/stage
  receipts. `ConsentRecorder.grant_spoken` separately consumes the record receipt;
  no conversion to fake DTMF. A legacy DTMF mode is explicit synthetic fixture only
  and is not the requested user experience. Record only synchronized actually sent
  frames. Independent caller-only withdrawal detection and validated media/control/
  ASR heartbeat must continue even during manager join; speech uncertainty or
  stale monitoring erases the buffer. Hangup from the exact leg is required for
  export. Ogg Opus 12kbps remains memory-only. No user files are written or shared
  by the adapter. Do not record simultaneously with live manager join until separate
  recording consent for the actual mixed participants and the after-send hooks are
  tested. A synthetic controller can attest a known single injected speaker, but
  ordinary Vosk alone cannot identify whether background/other voices overlap; real
  grants remain disabled until that is verified externally.

## Tests

Run pure contract tests on an isolated development process:

```sh
cd deploy/asterisk/rose_advanced
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -p 'test_*.py' -v
```

The private integration harness must obtain the trusted existing Rose clip
manifest (paths and SHA256 checks), Vosk model, Qwen GGUF model and its runtime
separately; do not check any voice or caller audio into source control.
Use `SpeechBank`, `LocalIntent` on a local-only port, `VoskInput`,
`Rehearsal(training_review=True)` and `AudioRehearsal.turn(pcm16k)` on
synthetic Persian test files. Unit and isolated socket tests prove policy,
format and protocol contracts, not real customer performance.

## Before any real call

Leave production disabled. Independently validate local Asterisk isolated audio,
real scheduler and response timing, voice disclosure intelligibility and
approval, independent spoken-consent collection windows with single-speaker
validation and reliable ASR withdrawal while manager joins, opt-out state, transport failure cleanup, and private
authorized storage/access. A model benchmark, test clip, or passing socketpair
does not prove a phone call works. Never enable an external customer queue using
this rehearsal module.

## Typed BMI and appointment action rehearsal (Rose and Davoodi)

The action controller is independent of knowledge text. Staff's visible Persian bracket annotations are stripped before speaking, never interpreted. A future approved machine field may supply the finite enum `BMI`, `SLOTS` or `BOOK`; the only controlled template markers are `[ACTION:BMI]`, `[ACTION:SLOTS]`, `[ACTION:BOOK]` and must match that independent metadata. The model can never provide a tool name or argument or execute an action merely by emitting a bracket. Arbitrary, malformed or mismatched machine directives fail closed.

In `rose_actions.py` all numbers are typed, not audio-generated. Adult BMI computes kilograms divided by metres squared and the approximate 18.5-to-less-than-25 reference range (CDC: https://www.cdc.gov/bmi/adult-calculator/bmi-categories.html). It needs confirmed age ≥20, general non-special-context screening and exact verified height/weight in centimetres/kilograms, then a confirmation bound to those values and the session. No diagnosis, individual target weight, treatment, or persistence. Children, pregnancy/special contexts, unclear units or implausible values need human assessment. Reading numeric results aloud requires a separately reviewed, same-voice dynamic audio path; it is not implemented here.

The Staff adapter `core/voice_booking_rehearsal.py` is not registered as a URL or a live endpoint. It reuses Staff's real `_clinic_branches`, `visit_appointment_time_choices` (15-minute slots, 09:00–18:00), active `VisitAppointment` occupancy, local Tehran time and Friday closure. Explicit center allowlist and ISO day are required. An offer is bound to the session, assistant, exact center, calendar day and time; a change invalidates confirmation. The final read-only check locks the same Branch used by the earlier voice booking pilot, rechecks the same calendar and returns only `dry_run_available` or `slot_conflict` using an idempotent offer UUID. Neither state holds or reserves a slot, creates a patient/appointment, sends a message or generates a count. Real booking still needs the earlier pilot's atomic branch lock and database conditional uniqueness, with a verified caller confirmation of the exact spoken slot, an independently provisioned token and allowed caller/call lease, and idempotent receipt from a committed transaction. The previous writing endpoint is **not** brought into this PR.

The report helper counts only actual answered call events linked to an existing booked/arrived/completed Staff appointment, a matching dedicated non-login Rose/Davoodi actor, and a server-side committed booking audit receipt binding call UUID, actor and appointment ID. Cancelled/no-show, unlinked, unmatched or duplicate receipts, and every dry-run are excluded. No dashboard route/field is activated by this branch. Existing booked-by-Rose audit receipts without a call/assistant binding need reconciliation before attribution, not invented counts. The real transaction must link the exact appointment to that call only once.

Local tests use a test-only in-memory database and synthetic appointments; hosted CI uses a separate PostgreSQL service and checks the actual Staff unique-slot constraint and race recheck. Never set an existing production database URL when running these tests. No real patient appointment or live action is authorized by this code.
