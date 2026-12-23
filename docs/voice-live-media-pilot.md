# GreenLife live media pilot (NOT deployed / NOT a phone listener)

The existing Staff listening/direct-join buttons intentionally remain disabled.
This draft implements a separate browser preview, authenticated gateway and
memory-only bidirectional media relay, so that the next isolated integration
can move actual audio instead of showing a cosmetic active indicator.

## Actual data path tested
Synthetic 8 kHz PCM frames traversed a real request/response over an in-process
Unix socket pair: runtime-side frames -> manager-side receiver, and manager-side
mic frames -> runtime receiver after separate join consent. Tests run without a
phone, real caller, recording, public listener, storage or production route.
The Staff page uses Web Audio and microphone capture; browser syntax has been
checked, but human listening quality and real-time browser/PBX latency are not
yet verified.

## Consent contract (mandatory, before real use; updated user-directed UX)
- Natural spoken consent only. Separate concise Rose disclosures for listening,
  joining, and recording, each followed by a direct request to respond «بله یا نه».
  Do not tell the caller to press any telephone key. Explain that consent can be
  withdrawn at any time by asking to stop.
- A trusted call controller must attest the exact disclosed prompt's entire
  playback, exact call UUID and remote channel Uniqueid, drain all earlier
  or overlapping audio, and capture the first short post-prompt utterance
  in that specific mode. Only a high-confidence exact unambiguous affirmative
  from that channel in that window can grant that specific permission. Silence,
  negation, ambiguity, mixed/unknown speakers, stale speech, noise, uncertain
  ASR and failure are never consent. No raw utterance or audio is persisted.
- Mid-call spoken withdrawal must be watched independently of normal bot
  responses even during a manager join; conservatively revoke recording and
  monitoring on explicit stop, ambiguous stop-like speech or unavailable
  continuous permission. Opt-out clears pending media and recording buffers.
  Do not infer legal consent or speaker identity from ASR alone; real activation
  remains locked until the single remote participant and withdrawal mechanism
  are validated. DTMF tests below establish transport only; the optional internal
  DTMF safety guard is not the consent UX and no key-press instruction is voiced.
- Manager gateway separately enforces authenticated executive/superuser access,
  HTTPS, Django CSRF, and access audit; worker and manager tokens are different,
  private random secrets. Manager key is one-call and bound to authenticated
  account; no phone number is returned. Only one manager can connect, direct
  join must be freshly announced, and access expires within 5 seconds without
  manager heartbeat; a stale runtime lease after 2 seconds also closes access. Audio is capped to 240 ms and stays in memory only.
  Calls expire after 3 minutes; use in a bounded, explicitly authorized pilot.

## Transport to be integrated and verified before enabling
The current isolated Asterisk pilot is EAGI with cached prompt playback, not
a live bidirectional mixer. Asterisk AudioSocket (official documentation:
https://docs.asterisk.org/Configuration/Channel-Drivers/AudioSocket/ ) can carry
8 kHz PCM and DTMF on a separate local pilot path, if the necessary modules are
actually available on the isolated installation. Alternatively ARI external
media may be considered after validating local module support. Read-only server check on 2026-12-23 confirms isolated Asterisk 22.2.0,
app_audiosocket and res_audiosocket already loaded and Application AudioSocket
available. No service modification was made. **Important:** the exact
[22.2.0 application source](https://raw.githubusercontent.com/asterisk/asterisk/22.2.0/apps/app_audiosocket.c)
forwards voice only. Unlike newer branch documentation, DTMF cannot be assumed
to arrive via this application. The earlier disposable DTMF fixture validated the independent transport control mechanism only. The current user-directed natural spoken UX requires the separate trusted ASR consent gate before any media relay opens; bind each exact prompt, reply window and receipt to the same answered call's single-use UUID and Uniqueid. Mid-call withdrawal requires a separately
verified control channel (e.g. an isolated and scoped DTMF-event stream) or a
tested fail-closed stop signal. The AMI opt-out guard in this draft binds only the exact call Uniqueid, handles received DTMF 2 and hangup irrevocably, and fails closed on disconnect or missing authenticated same-channel heartbeat within one second. The actual AMI transport/controller remains to be verified. Do not silently substitute ASR guesses for
explicit affirmative consent; if the stop mechanism is unavailable, do not
open the media relay.

The draft now contains a framed AudioSocket worker adapter and tests using a
socketpair. It only accepts an already-connected socket, a matching UUID and
single-use runtime receipt attesting the actual disclosed, specific affirmative consent (spoken gate for the intended UX; DTMF fixture is synthetic only),
and a continuous permission callback. It mixes caller + prior actually sent
audio for listening, sends manager mic frames only during a permitted join,
suppresses bot audio while joined, and drops/clears frames on revoke, lease
change, hangup and timeout. Synthetic tests verify audio reaches the simulated
AudioSocket peer and opt-out immediately stops further exchange. The adapter
does not listen on a port, start calls or include a dialplan; the trusted
controller still needs to produce the consent receipt from real prompts and
implement/verify the continuous permission callback. No call initiation,
main PBX or internal-extension changes are included.

The relay has no public TCP listener. It binds a 0600 Unix socket in a private
0700 directory; connecting Staff would require a deliberate private socket
mount and appropriately scoped separate tokens. Both the relay and the HTTPS
Staff gateway default to disabled unless VOICE_LIVE_PILOT_ENABLED is explicitly
set **and** VOICE_LIVE_RUNTIME_VERIFIED is set. Missing, unavailable or invalid configuration is an error; never imply
that a call can be joined merely because a button is visible.

Before production: keep both flags off until the actual control channel and receipt wiring are verified; run isolated synthetic local Asterisk channel test (no external
dial), then an explicitly authorized, consented test call with known recipient.
Check audible both directions, latency, independent revocation, hangup cleanup,
absence of persisted raw audio, permissions from non-manager, audit entries,
and restoring the old path. Do not enable a general queue or change public
phone routing. Keep Staff desk buttons disabled until that verification passes.

## Isolated hardware/server validation (2026-12-23)

GitHub Actions [run 51414763665](https://github.com/javaher9/greenlife-staff/actions/runs/51414763665) succeeded on the actual host, launching and cleaning up an entirely separate temporary Asterisk 22.2.0 process with autoload disabled and local channels only. It copied packaged XML documentation into its own disposable data directory, with separate run directory, Unix CLI socket and loopback AMI/AudioSocket ports. The exact observations were:

- Two independent local DTMF `Read` operations returned the expected affirmative values (mechanism test, not a human recipient consent test).
- Actual Asterisk AudioSocket PCM echoed in both directions across an isolated Local channel; no SIP channel driver or external call involved.
- Actual AMI `DTMFEnd` Received digit 2 matched the exact Local channel Uniqueid and the synthetic AudioSocket stream was closed immediately.
- Temporary process stopped. No production service, phone route, existing extension or caller recording was changed.

The reproducible lab fixture is `deploy/asterisk/pilot/test_local_asterisk_lab.py`. It only runs when explicitly invoked on a host that already has the separate native Asterisk package installed. This proves the three transport/control mechanisms; the real EAGI/BotFrame orchestration, trusted consent receipt generation from actual prompts, continuous AMI heartbeat/controller integration, and signed-in Staff browser are still untested end to end. Both live flags remain OFF.

## Integrated rehearsal status
The actual Vosk and Rose BotFrame from #536 were also exercised over a local socketpair with the #534 adapter, manager listening and a synchronized after-send recorder. A synthetic Persian caller asked whether the assistant heard them; the expected Rose hello clip was emitted, and a separate synthetic recording consent witness allowed the synthetic PCM to be encoded as Ogg Opus only in memory after the synthetic Hangup witness (13,561 bytes, no file written or published). This is independent from the successful disposable Asterisk mechanism test above.

The draft `deploy/asterisk/pilot/integrated_local_lab.py` combines these with same-voice notice WAVs and exact-channel DTMF receipts **as a transport-only legacy fixture, not the requested spoken-consent UX** on a new disposable Local Asterisk process. It performs the known deterministic greeting turn via actual Vosk and policy; the Qwen semantic branch is independently benchmarked, not exercised by that particular hello fixture. The manager test uses the actual private relay API and synthetic PCM (not a signed-in production browser). Recording and join are intentionally separate calls. It remains unrun until the single self-hosted runner is free after the unrelated Staff deployment and the private synthetic archive has been encrypted for transport. No audio files or credentials are included in this PR.
