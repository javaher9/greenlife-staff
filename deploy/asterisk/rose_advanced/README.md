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
* Recording is memory-only, **off until independently consented**. The trusted
  controller must bind an exact call UUID and channel Uniqueid, play a separately
  approved recording disclosure identifying the intended recipient of the recording,
  attest completed playback with the specific approved clip hash, and receive
  DTMF digit 1 from that exact remote channel. Record only synchronized sent
  assistant/caller frames, no pre-consent audio. Digit 2 or stale/failed permission
  erases the buffer, with no rearming; Hangup from the same channel is required
  for export. Ogg Opus 12kbps is optional and remains in memory. No files are
  written or shared by the adapter. Do not use this recording path simultaneously
  with a live manager join until both the additional consent and actual sent
  manager audio hooks have been validated.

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
approval, exact consent/withdrawal control event wiring (AudioSocket 22.2 does
not carry mid-call DTMF), opt-out state, transport failure cleanup, and private
authorized storage/access. A model benchmark, test clip, or passing socketpair
does not prove a phone call works. Never enable an external customer queue using
this rehearsal module.
