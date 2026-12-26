# Banafshe one-click pilot (40332149) – disabled by default

The existing call-plaque dial control uses the private TLS Asterisk AMI transport
only for an explicitly enrolled Banafshe account and one or two designated
clinic-owned test numbers. It never falls back to another dial method after an
uncertain AMI response. No customer calls, recording or line changes are caused
by installation or by viewing a lead. All other employees retain existing dialing.

Before enabling:
- Verify live DID 40332149 registration, actual Banafshe account ID/username,
  actual PJSIP extension and availability. Do not infer from an ambiguous alias.
- Provision private TLS AMI credentials dedicated to this pilot and the fixed
  PBX context greenlife-oneclick-2149. Verify that context enforces exactly
  the 40332149 outbound trunk, the clinician-owned approved test-number
  allowlist, no other routes or passthrough, and the single extension.
  Reject simultaneous calls, disallow recording and prevent calling emergency,
  premium, international or other numbers. Caller ID alone is not trunk proof.
- Environment GREENLIFE_ONECLICK_BANAFSHE_AMI is off when absent:
  explicit enabled=true, mode=test, line=40332149,
  operator_id, operator_username, extension, private TLS host/port/ca_file,
  dedicated username/secret, test_phone_numbers (1–2 canonical Iranian mobiles).
  Keep credentials in existing secret management, never the repo/UI/logs.
- Use a synthetic assigned lead with approved clinic-owned number, verify one
  click rings operator's phone then connects one authorized test destination.
  Verify CDR/trunk from PBX side; a queued AMI request is not proof of a call.
  Check denial of other users, unassigned leads, opt-outs, repeat clicks,
  mismatched alternative number, unavailable PBX and no fallback auto-dial.
- Do not enable until the above is verified. Remove configuration to disable.
  Actual customer enablement requires a separate authorization after test.

## Incoming route (design only, no PBX change)

After the actual existing authenticated inbound trunk and exact DID are
confirmed, preserve the original route. Add only the exact provider-observed
40332149 destination (never a wildcard/prefix) to an isolated context.
Other DIDs are untouched. Candidate context, intentionally not deployable
until verified endpoint and original route are documented:

```asterisk
[greenlife-pilot-2149]
exten => s,1,NoOp(greenlife-2149-pilot)
 same => n,Answer()
 same => n,TryExec(Playback(greenlife/banafshe-welcome))
 same => n,Dial(PJSIP/<VERIFIED_BANAFSHE_ENDPOINT>,25)
 same => n,GotoIf($["${DIALSTATUS}" = "ANSWER"]?done)
 same => n,TryExec(Playback(greenlife/banafshe-unavailable))
 same => n(done),Hangup()
```

Greeting agreed with owner: «سلام، من دستیار صوتی خانم بنفشه هستم.
گوشی خدمتتون، لطفاً چند لحظه منتظر بمونید.»
Optional busy/no-answer message for approval: «خانم بنفشه در حال حاضر
امکان پاسخگویی ندارند. لطفاً کمی بعد دوباره تماس بگیرید.»

Only Banafshe's verified endpoint. No microphone recording, closed agent
conversation, voicemail, other extension, patient data or AI intake. Verify
all existing recording hooks and reporting paths; IVR Answer() is not agent
answer, do not count it as a successful conversation. Do not deploy an
unreviewed voice recording or synthetic TTS. Initial test uses explicit
authorized caller and internal endpoint; rollback restores only the exact
original 2149 route. The historical OPTIONS probe is not registration proof.
