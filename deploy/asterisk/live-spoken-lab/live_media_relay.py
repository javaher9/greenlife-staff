"""Consent-gated, memory-only narrowband media relay for the isolated voice pilot.

Not a dialer. Not a recorder. The telephony adapter must supply frames from a
single authorized call and attest the actual spoken disclosure/recipient response.
This module intentionally cannot connect to an Asterisk channel or telephone.
"""
import base64
import hmac
import os
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field

FRAME_BYTES = 320  # mono signed little-endian PCM, 8 kHz, 20 ms
FRAME_LIMIT = 12   # at most 240 ms; stale frames are dropped
LEASE_SECONDS = 5
WORKER_LEASE_SECONDS = 2
CALL_LIMIT_SECONDS = 180
MAX_CALLS = 8
MODES = frozenset({"listen", "join"})


class Denied(Exception):
    pass


@dataclass
class Call:
    lease: str
    expires: float
    assistant: str
    listen: bool = False
    join: bool = False
    announced: bool = False
    manager: str = ""
    manager_key: str = ""
    mode: str = ""
    heartbeat: float = 0
    worker_heartbeat: float = 0
    media_generation: int = 0
    rx: deque = field(default_factory=lambda: deque(maxlen=FRAME_LIMIT))
    tx: deque = field(default_factory=lambda: deque(maxlen=FRAME_LIMIT))


class Relay:
    def __init__(self, enabled=False, now=time.monotonic):
        self.enabled = enabled is True
        self.now = now
        self._calls = {}
        self._lock = threading.RLock()

    def _clear_manager(self, call):
        call.manager = call.manager_key = call.mode = ""
        call.heartbeat = 0
        call.rx.clear()
        call.tx.clear()
        # Direct joining always requires a fresh announcement, even after a
        # manager disconnects. Listening consent can remain for this call.
        call.join = call.announced = False

    def _sweep(self):
        if not self.enabled:
            self._calls.clear()
            raise Denied("disabled")
        for key, call in list(self._calls.items()):
            if self.now() >= call.expires or self.now() - call.worker_heartbeat >= WORKER_LEASE_SECONDS:
                call.rx.clear()
                call.tx.clear()
                del self._calls[key]
            elif call.manager and self.now() - call.heartbeat >= LEASE_SECONDS:
                self._clear_manager(call)

    def _call(self, call_id):
        self._sweep()
        call = self._calls.get(call_id)
        if not call:
            raise Denied("unavailable")
        return call

    def _worker(self, call_id, lease):
        call = self._call(call_id)
        if not isinstance(lease, str) or not hmac.compare_digest(call.lease, lease):
            raise Denied("unavailable")
        call.worker_heartbeat = self.now()
        return call

    def _manager(self, call_id, manager, key):
        call = self._call(call_id)
        if not call.manager or manager != call.manager or not isinstance(key, str) or not hmac.compare_digest(call.manager_key, key):
            raise Denied("unavailable")
        if not call.listen or (call.mode == "join" and not (call.join and call.announced)):
            self._clear_manager(call)
            raise Denied("consent revoked")
        call.heartbeat = self.now()
        return call

    def open_call(self, assistant="rose"):
        """Worker invokes only for an isolated, answered, authorized pilot."""
        if not isinstance(assistant,str) or not re.fullmatch(r"[a-z][a-z0-9-]{1,11}",assistant):
            raise Denied("invalid assistant")
        with self._lock:
            self._sweep()
            if len(self._calls) >= MAX_CALLS:
                raise Denied("capacity")
            call_id = secrets.token_urlsafe(24)
            call = Call(secrets.token_urlsafe(32), self.now() + CALL_LIMIT_SECONDS, assistant, worker_heartbeat=self.now())
            self._calls[call_id] = call
            return {"call_id": call_id, "worker_lease": call.lease}

    def consent(self, call_id, lease, mode, granted, disclosure, announcement=False):
        """Worker-only attestation from *this* call; never infer consent.

        A true signal means the adapter played the specified notice and
        verified an affirmative response (e.g., explicit DTMF). Absence,
        ambiguity or refusal is false. A manager cannot call this method.
        """
        if mode not in MODES or type(granted) is not bool or type(announcement) is not bool:
            raise Denied("invalid consent")
        with self._lock:
            call = self._worker(call_id, lease)
            if mode == "listen":
                call.listen = granted and disclosure == "listen-v1"
                if not call.listen:
                    self._clear_manager(call)
            else:
                # Joining is a distinct, freshly announced action, not implied
                # by permission to list(en) or previous join consent.
                call.join = bool(call.listen and granted and announcement and disclosure == "join-v1")
                call.announced = call.join
                if not call.join and call.mode == "join":
                    self._clear_manager(call)
            return {"listen": call.listen, "join": call.join}

    def available(self):
        """Only the trusted manager gateway may call this."""
        with self._lock:
            self._sweep()
            return [{"call_id": cid, "assistant": c.assistant, "can_listen": c.listen and not c.manager,
                     "can_join": c.listen and c.join and c.announced and not c.manager}
                    for cid, c in self._calls.items() if c.listen]

    def connect(self, call_id, manager, mode):
        if not isinstance(manager, str) or not re.fullmatch(r"[0-9]{1,20}", manager) or mode not in MODES:
            raise Denied("unavailable")
        with self._lock:
            call = self._call(call_id)
            if call.manager or not call.listen or (mode == "join" and not (call.join and call.announced)):
                raise Denied("consent or exclusive access unavailable")
            call.manager = manager
            call.manager_key = secrets.token_urlsafe(32)
            call.mode = mode
            call.media_generation += 1
            call.heartbeat = self.now()
            call.rx.clear()
            call.tx.clear()
            return {"manager_key": call.manager_key, "mode": mode}

    @staticmethod
    def _frames(frames):
        if not isinstance(frames, list) or not 1 <= len(frames) <= FRAME_LIMIT:
            raise Denied("invalid media")
        clean = []
        for frame in frames:
            if not isinstance(frame, str) or len(frame) != 428:
                raise Denied("invalid media")
            try:
                raw = base64.b64decode(frame, validate=True)
            except (ValueError, TypeError):
                raise Denied("invalid media") from None
            if len(raw) != FRAME_BYTES:
                raise Denied("invalid media")
            clean.append(raw)
        return clean

    def _drain(self, queue):
        out = [base64.b64encode(raw).decode("ascii") for t, raw in queue
               if self.now() - t <= FRAME_LIMIT * 0.02]
        queue.clear()
        return out

    def worker_exchange(self, call_id, lease, incoming):
        """Worker pushes *mixed* current call audio and pulls manager mic audio.

        No historical frames are kept. The adapter must stop any injection
        immediately if join state is lost; returned frames are at most 240 ms.
        """
        clean = self._frames(incoming)
        with self._lock:
            call = self._worker(call_id, lease)
            if call.manager and call.listen:
                call.rx.extend((self.now(), frame) for frame in clean)
            joining = bool(call.manager and call.mode == "join" and call.listen and call.join and call.announced)
            frames = self._drain(call.tx) if joining else []
            if not joining:
                call.tx.clear()
            return {"joined": joining, "generation": call.media_generation if joining else 0, "frames": frames}

    def manager_exchange(self, call_id, manager, key, mic=None):
        clean = [] if mic is None else self._frames(mic)
        with self._lock:
            call = self._manager(call_id, manager, key)
            if mic is not None and call.mode != "join":
                raise Denied("microphone unavailable in listening mode")
            if clean:
                call.tx.extend((self.now(), frame) for frame in clean)
            return {"frames": self._drain(call.rx), "mode": call.mode}

    def disconnect(self, call_id, manager, key):
        with self._lock:
            call = self._manager(call_id, manager, key)
            self._clear_manager(call)

    def end(self, call_id, lease):
        with self._lock:
            call = self._worker(call_id, lease)
            self._clear_manager(call)
            del self._calls[call_id]


def from_environment():
    # Explicitly disabled unless a controlled pilot enables the service.
    return Relay(enabled=(os.environ.get("VOICE_LIVE_PILOT_ENABLED") == "1"
                          and os.environ.get("VOICE_LIVE_RUNTIME_VERIFIED") == "1"))
