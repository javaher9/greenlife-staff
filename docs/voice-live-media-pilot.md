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

## Consent contract (mandatory, before real use)
- Runtime first asks for permission to listen live: «من دستیار صوتی گرین‌لایف هستم.
  آیا اجازه می‌دهید مدیر مجاز در همین تماس برای بررسی کیفیت، گفتگو را زنده بشنود؟
  صدا ضبط نمی‌شود. اگر موافق هستید 1 و در غیر این صورت 2 را بزنید.»
- Separately, before direct join: «آیا اجازه می‌دهید مدیر مجاز وارد همین مکالمه شده
  و با شما صحبت کند؟ برای موافقت 1، برای مخالفت 2 را بزنید.»
- Only the pilot runtime, after playing the entire disclosure and seeing the
  explicit affirmative response, can transmit the respective consent signal
  with its per-call worker lease. Silence, ambiguous speech, decline, error and
  hangup must never be interpreted as consent. The runtime must provide a way
  to withdraw: «هر زمان خواستید این دسترسی قطع شود، 2 را بزنید یا درخواست توقف کنید.»
  Revocation clears buffers, removes/revokes manager access and stops injection.
  Do not persist the caller's audio or transcript.
- Manager gateway separately enforces authenticated executive/superuser access,
  HTTPS, Django CSRF, and access audit; worker and manager tokens are different,
  private random secrets. Manager key is one-call and bound to authenticated
  account; no phone number is returned. Only one manager can connect, direct
  join must be freshly announced, and access expires within 5 seconds without
  manager heartbeat. Audio is capped to 240 ms and stays in memory only.
  Calls expire after 3 minutes; use in a bounded, explicitly authorized pilot.

## Transport to be integrated and verified before enabling
The current isolated Asterisk pilot is EAGI with cached prompt playback, not
a live bidirectional mixer. Asterisk AudioSocket (official documentation:
https://docs.asterisk.org/Configuration/Channel-Drivers/AudioSocket/ ) can carry
8 kHz PCM and DTMF on a separate local pilot path, if the necessary modules are
actually available on the isolated installation. Alternatively ARI external
media may be considered after validating local module support. The next adapter
must bind its socket to a particular answered, permitted call, handle media in
both directions, mix the exact two sides for the listener, and stop mic
injection immediately on revocation, timeout or loss of relay. It must also
provide the real consent prompts and confirmation; this draft does not contain
such an adapter or dialplan. No call initiation, main PBX or internal-extension
changes are included.

The relay has no public TCP listener. It binds a 0600 Unix socket in a private
0700 directory; connecting Staff would require a deliberate private socket
mount and appropriately scoped separate tokens. Both the relay and the HTTPS
Staff gateway default to disabled unless VOICE_LIVE_PILOT_ENABLED is explicitly
set. Missing, unavailable or invalid configuration is an error; never imply
that a call can be joined merely because a button is visible.

Before production: isolated synthetic local Asterisk channel test (no external
dial), then an explicitly authorized, consented test call with known recipient.
Check audible both directions, latency, independent revocation, hangup cleanup,
absence of persisted raw audio, permissions from non-manager, audit entries,
and restoring the old path. Do not enable a general queue or change public
phone routing. Keep Staff desk buttons disabled until that verification passes.
