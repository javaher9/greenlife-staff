# Recording v2 (draft: isolated synthetic integration only)

This stacked proposal extends the guarded Rose brain in #536. It does **not**
enable recording, live listening, a public API, a SIP route, or automatic calls.
Do not deploy it as a production recorder. Actual recipient/remote-speaker
verification and authenticated Staff integration remain release blockers.

## Call sequence

1. Use the ordinary conversation controller, including the verified early
   turn-taking behavior at `de35c75f7d18a230a1d4bde2f678811e4c395073`.
   Caller identity questions repeat the introduction; early answers do not
   themselves grant permission. Ordinary continuation and recording are
   independent state machines.
2. Only once ordinary continuation is granted, if the approved recording policy
   requests it, play the approved natural withdrawal notice, then the explicit
   record question. Both notices are exact hash-pinned and their complete
   playback is witnessed. The short recording question identifies the recording
   purpose and who may review it. No keypad required. No reuse of an earlier yes.
3. Only a fresh, purpose-bound, high-confidence spoken agreement with trusted
   single intended remote-speaker/leg verification creates the one-shot record
   receipt. Any refusal, silence, ambiguity, overlap, stale or mismatched leg, or
   loss of trusted control means no recording. No audio buffer exists before
   grant. In the draft, `mode="synthetic"` is the **only** enabled mode. ASR
   confidence alone is not a trusted speaker attestation.
4. A recording-specific refusal is consumed by the recording controller, not
   forwarded as the ordinary conversation's "no" intent. The normal dialogue
   remains active: after «نه» to recording, Rose can still answer «قیمت چنده؟».
   An explicit request to end the call terminates it. No automatic recording
   reprompt.
5. Only after successful media send, append the synchronized caller/bot 8 kHz
   PCM frames to a bounded memory-only buffer. An independent consent guard
   observes caller-only utterances and control/media heartbeats; any withdrawal,
   uncertain possible withdrawal, missing heartbeat, or failed ASR deletes the
   buffer immediately. Record-specific «ضبط نکنید» is consumed and the ordinary
   conversation may continue. Explicit «تماس رو قطع کنید» ends it. No live
   stream or listening endpoint is present.
6. On matching normal hangup only, with no pending ASR and a valid guard,
   encode in memory to mono voice Opus at 12 kbit/s (~90 KB/min excluding small
   container overhead). No raw WAV or transcription file is persisted. A cap
   of 120 seconds applies to this isolated prototype; future call-length policy
   requires approval. Non-normal end or unresolved state discards everything.
7. Only after final valid receipt store encrypted authenticated data: AES-256-GCM
   with random nonce, call UUID as associated data, private mode 0700 directory,
   files 0600, atomic non-overwriting seal, no caller number or raw transcript.
   Access requires a trusted server-authenticated owner subject matching the
   encrypted owner plus a fresh policy check. No public/static URL or sharing.
   Every access and deletion uses category-only audit events. Revocation deletes
   this call's sealed object; retention is capped at seven days in this draft,
   with an explicit purge method. A backup policy and deletion of historical
   backup copies must be reviewed before any production storage.

## Release gates (not met)

- Trusted isolated Asterisk control identity + caller-only exact remote leg and
  single speaker verification for real consent and withdrawal. Do not replace
  this with an assertion based on ASR text alone.
- Verify actual remote recording prompt audio in Persian, recipient's capacity to
  understand the notice, and separate spoken affirmative; a clinic manager's
  approval of the voice is not recipient consent.
- Real Staff auth middleware, owner-only object access, revocation and retention
  jobs, deny-by-default feature flag, encrypted key provisioning/backup policy,
  security/privacy review, synthetic-to-actual controlled test authorized by the
  recipient. No shared media folder, public URL, covert listening, or recording
  without disclosure.
- The actual-call button remains disabled. A normal call without consent is a
  valid unrecorded conversation; UI must distinguish it from call failure.
- No automatic dialing, no SMS/WhatsApp, no appointment writes or model actions
  are introduced by this proposal.

## Tests

The dedicated workflow runs only on a disposable GitHub-hosted Ubuntu runner,
not the clinic server. It tests record state separation, exact refusal/unclear
and contextual-yes not granting recording, independent withdrawal and call
stop, no pre-consent recording buffer, invalid/expired control, normal hangup
Opus, encrypted-only private file, failed access/owner mismatch, tamper,
duplicate, retention and revocation.

Prior actual no-SIP Local transport tests: early barge-in G711/noise
`51428523776`, ordinary identity/contextual yes and FAQ `51427038929`,
combined ordinary gate + distinct record spoken yes/no/withdrawal
`51426411587`. Those used only synthetic fixtures. They do not authorize
recording real callers.
