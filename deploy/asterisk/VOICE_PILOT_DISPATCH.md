# Voice pilot dispatch control plane (disabled by default)

This is only a restricted control plane for a later trusted worker. It does not originate any call, send SMS or WhatsApp, book an appointment, record audio, change Asterisk, or enable inbound routing.

## Activation prerequisites
- Complete an approved real-person pilot, including actual SIP media, human confirmation before transfer, stop/opt-out, and no-answer/hang-up cases.
- An authorized operator must add explicit consent evidence for each number in the existing Staff desk. The first pilot is limited to Iranian mobile numbers, at most 50 explicitly selected prospect IDs. No random or imported bulk calls.
- Configure a new separate, randomly generated 32+ character runtime secret, stored on the worker, and its SHA-256 in the Staff runtime. Do not reuse knowledge or telemetry secrets.
- Set `VOICE_DISPATCH_ASSISTANTS=rose,davoodi` and `VOICE_DISPATCH_PILOT_IDS=<comma separated confirmed IDs>` only on an authorized pilot. `VOICE_DISPATCH_ENABLED=1` must be set by an authorized operator after the above; unset defaults to disabled. No secret or default ID is provided.
- Use HTTPS, trusted worker network restriction, one active attempt per assistant, and operator-approved calling hours.

## Protocol
POST JSON with a Bearer token to `/api/private/phone-center/voice-pilot/<action>/`. Every response is non-cacheable. Each call accepts the exact fields specified.
1. `claim`: `assistant`, new UUID `request_id`. Returns a 60-second lease and prospect ID, **not the phone**. Retry the same request UUID safely. No eligible job means `job:null`.
2. `start`: `lease_id`. Rechecks consent, explicit allowlist and status under a DB lock, then returns the canonical phone exactly once. The worker must use the single returned response and may not retry the physical dial if delivery or channel state is uncertain. A returned phone is authorization to prepare one pilot attempt, not proof of a call. Stop if permission has been revoked or the worker is asked to abort.
3. `complete`: `lease_id`, `dial_confirmed:true` (only after the provider actually accepted one dial), `answered` boolean, `duration_seconds` integer, and `outcome` of `unanswered`, `declined`, `interested`, or `review`. This creates one immutable call event on the UUID lease and is idempotent for the same result. No claims of transfers, appointments, SMS, recordings, or transcripts are accepted.
4. `stop`: `lease_id`, `reason:opt_out` only after explicit refusal of future contact on a started call, or `reason:abort` when uncertain. Opt-out prevents redial; abort marks the prospect failed for manual review and does not manufacture an actual call event. An started attempt never expires into a retry automatically.

The existing Staff stop action is honored before start; a completed event preserves cancellation. On disabling dispatch, new claims/starts are rejected, but authenticated callbacks for existing started leases still complete, avoiding loss of actual call outcomes. Operator stop during a call still needs a worker-side hangup/consent polling integration before real rollout. A trusted worker must not infer medical advice from this limited pilot. Validate logs and permissions before production activation.
