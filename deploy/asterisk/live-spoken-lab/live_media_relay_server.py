"""Private Unix-domain HTTP relay, with separate worker and Staff tokens.

The socket must be in a 0700 directory owned by the service account. No
internet listener is opened. This pilot is not executed by Staff deployment.
"""
import contextlib
import hmac
import json
import os
from pathlib import Path
from http.server import BaseHTTPRequestHandler
from socketserver import UnixStreamServer
from live_media_relay import Denied, from_environment

MAX_BODY = 8192
WORKER_ACTIONS = {
    "open": "open_call", "consent": "consent",
    "exchange": "worker_exchange", "end": "end",
}
MANAGER_ACTIONS = {
    "available": "available", "connect": "connect",
    "exchange": "manager_exchange", "disconnect": "disconnect",
}


def dispatch(relay, role, action, params):
    actions = WORKER_ACTIONS if role == "worker" else MANAGER_ACTIONS if role == "manager" else {}
    if action not in actions or not isinstance(params, dict):
        raise Denied("unavailable")
    try:
        result = getattr(relay, actions[action])(**params)
    except (TypeError, ValueError, KeyError):
        raise Denied("invalid request") from None
    return {"ok": True, "result": result}


def server_factory(relay, worker_token, manager_token):
    if (not all(isinstance(t,str) and len(t)>=32 for t in (worker_token,manager_token))
            or hmac.compare_digest(worker_token,manager_token)):
        raise Denied("distinct private tokens required")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            # Neither authorization, call handles nor audio may reach logs.
            pass

        def do_POST(self):
            role = ""
            supplied = self.headers.get("Authorization", "")
            for name, secret in (("worker",worker_token),("manager",manager_token)):
                if hmac.compare_digest(supplied, "Bearer " + secret):
                    role = name
            try:
                if (not role or self.path != "/exchange"
                        or self.headers.get("Content-Type") != "application/json"
                        or self.headers.get("Transfer-Encoding")
                        or not self.headers.get("Content-Length", "").isdigit()):
                    raise Denied("unavailable")
                size = int(self.headers["Content-Length"])
                if not 1 <= size <= MAX_BODY:
                    raise Denied("invalid request")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data,dict) or set(data) != {"action","params"} or not isinstance(data["action"],str):
                    raise Denied("invalid request")
                response = dispatch(relay, role, data["action"], data["params"])
                status = 200
            except (Denied, ValueError, UnicodeDecodeError, OSError):
                status = 403
                response = {"ok": False}
            except Exception:
                # Internal failures must not leak payloads or exception text.
                status = 503
                response = {"ok": False}
            payload = json.dumps(response, separators=(",",":")).encode()
            self.send_response(status)
            self.send_header("Content-Type","application/json")
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length",str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def setup(self):
            self.request.settimeout(2)
            super().setup()

    class Server(UnixStreamServer):
        allow_reuse_address = False

    return Server, Handler


def main():
    relay = from_environment()
    if not relay.enabled:
        raise SystemExit("Live media pilot is disabled")
    path = Path(os.environ["VOICE_LIVE_PILOT_SOCKET"])
    if not path.is_absolute() or path.exists() or path.is_symlink():
        raise SystemExit("New private socket path required")
    parent = path.parent
    stat = parent.stat()
    if parent.is_symlink() or stat.st_uid != os.getuid() or stat.st_mode & 0o077:
        raise SystemExit("Private service-owned 0700 directory required")
    server, handler = server_factory(relay,
        os.environ["VOICE_LIVE_WORKER_TOKEN"],os.environ["VOICE_LIVE_MANAGER_TOKEN"])
    os.umask(0o077)
    with server(str(path), handler) as service:
        try:
            path.chmod(0o600)
            service.serve_forever(poll_interval=.1)
        finally:
            with contextlib.suppress(FileNotFoundError):
                path.unlink()


if __name__ == "__main__":
    main()
