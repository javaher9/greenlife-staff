# Bounded voice inference, synthetic-only draft

The previous worker could remain pending indefinitely when ASR/classification
stalled. The callback would continue silence, even when a caller spoke again.
A pending future now expires after a monotonic bounded 10-second deadline
(including ASR and classifier; maximum allowed setting 12 seconds). A controller
can observe closing_ready even without a subsequent media frame. Closing drops
pending PCM, pre-roll, deferred speech and stale model responses, and exposes a
non-identifying close_reason (inference_timeout/inference_error/buffer_overflow/
controller_closed). A completed result polled after the deadline is not played.
Fresh deferred utterances have their own deadline.

This is transport-safe closure, NOT an acoustic stop recognition, consent
receipt, actual transfer, or do-not-contact decision. No production action,
credentials, patient data, recording, real call, or clinic runner is used.
Thread cancellation cannot kill a running Python/native inference; controller
must independently enforce a hard process deadline before any real deployment,
and any real human handoff must be separately authorized. No new voice clip is
generated or implied. A valid normal response before the deadline retains the
existing nonblocking PCM contract.

Local isolated evidence (parent ed889fd17fc59729f1ffaa49b68715fdd678eb6e):
84 tests (media bridge, guarded conversation, typed action) passed on synthetic
inputs. Five new regressions exercise fake monotonic clock, stalled worker,
late result, fresh deferred deadline, exception and invalid limits; existing
recording consent tests unchanged.

The previously measured eSpeak explicit-stop recognition misses remain blocked.
Do not infer exact stoppage from wrong Persian transcripts or tune forced yes
grammar. Natural nonpatient, consented, held-out Persian audio is still needed.
