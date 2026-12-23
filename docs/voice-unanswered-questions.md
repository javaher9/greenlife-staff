# Unanswered voice assistant questions — opt-in pilot contract

- The management phone-center desk includes an owner-only unanswered inbox. The
  queue is separate from reviewed answers, shows assistant/occurrence count, and
  contains a genuinely empty answer until a human writes one.
- No migration enables calls, recording, AI responses, or live capture.
  `VOICE_UNANSWERED_ENABLED` is off unless set to `1` and a separate
  `VOICE_UNANSWERED_TOKEN_SHA256` bearer digest is installed. Never reuse the
  knowledge-read or telemetry secret. Use HTTPS.
- The future authorized call adapter needs to obtain consent to preserve the
  *generalized question*, remove personal/medical details and create a concise
  generic question. Send only `assistant`, `question`, `generalized: true`,
  `consent: true` as JSON POST to `/api/private/phone-center/unanswered/`.
  Never send raw transcription, call IDs, phone numbers, addresses, names,
  diagnoses or private medical facts. Do not use raw audio ingestion.
- The server uses a deliberately restrictive vocabulary and character policy
  as a second guard. Unsupported questions are rejected, not retained; expanding
  that vocabulary requires review. No rejected text is echoed. The adapter must
  not retry rejected payloads.
- Count is per accepted receipt and assistant, not unique callers; the adapter
  should emit at most once per unknown question per consented conversation.
  Duplicate generic wording is grouped after normalizing punctuation, spaces and
  Arabic/Persian letters. A question already in the applicable bank does not
  create a new draft. Repeat capture never clears an answer or changes approval.
- A manager can save a draft answer or manually approve a non-empty answer.
  Only approved non-empty answers appear in the existing knowledge endpoint.
  The knowledge endpoint/voice engine still need separate authorization and
  an independently verified adapter. No audio/telephony integration in this PR.
