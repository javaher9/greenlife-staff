"""Disabled-by-default manager gateway to the isolated Unix-socket relay.

No telephony, database recordings, or external service here. Authorization is
checked on every request. The browser receives no service token or phone number.
"""
import http.client
import json
import os
import socket
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST
from django.contrib.auth.decorators import login_required

from .phone_assistant_desk_views import _owner
from .models import AuditLog

MAX_BODY = 8192
ACTIONS = {
    "available": frozenset(),
    "connect": frozenset({"call_id","mode"}),
    "exchange": frozenset({"call_id","key","mic"}),
    "disconnect": frozenset({"call_id","key"}),
}
REQUIRED = {
    "available": frozenset(),
    "connect": frozenset({"call_id","mode"}),
    "exchange": frozenset({"call_id","key"}),
    "disconnect": frozenset({"call_id","key"}),
}


def require_pilot(request):
    if (os.environ.get("VOICE_LIVE_PILOT_ENABLED") != "1"
            or os.environ.get("VOICE_LIVE_RUNTIME_VERIFIED") != "1"):
        raise Http404
    if not request.is_secure() or not _owner(request.user):
        raise PermissionDenied


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=2)
        self.path = path
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def relay_request(action, params):
    path = os.environ.get("VOICE_LIVE_PILOT_SOCKET","")
    token = os.environ.get("VOICE_LIVE_MANAGER_TOKEN","")
    if not os.path.isabs(path) or len(token)<32:
        raise OSError("pilot unavailable")
    connection = UnixConnection(path)
    try:
        payload = json.dumps({"action":action,"params":params}, separators=(",",":")).encode()
        connection.request("POST","/exchange",body=payload,
                           headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
        res = connection.getresponse()
        data = res.read(MAX_BODY+1)
        if len(data)>MAX_BODY:
            raise OSError("pilot unavailable")
        if res.status != 200:
            return None
        body = json.loads(data)
        # Only the configured private relay is trusted.
        if not isinstance(body,dict) or body.get("ok") is not True:
            return None
        return body
    finally:
        connection.close()


@login_required
@never_cache
@require_GET
@ensure_csrf_cookie
def live_pilot_page(request):
    require_pilot(request)
    return render(request,"core/phone_live_pilot.html")


@login_required
@never_cache
@require_POST
def live_pilot_exchange(request):
    require_pilot(request)
    # Django CSRF middleware applies; no csrf_exempt.
    try:
        if len(request.body)>MAX_BODY:
            raise ValueError()
        body=json.loads(request.body)
        action=body["action"]
        params=body["params"]
        if not isinstance(body,dict) or set(body)!={"action","params"} or action not in ACTIONS or not isinstance(params,dict):
            raise ValueError()
        if set(params)-ACTIONS[action] or REQUIRED[action]-set(params):
            raise ValueError()
        # Never allow a browser to assert consent, a peer identity, or a worker lease.
        if action!="available":
            params["manager"]=str(request.user.pk)
        result=relay_request(action,params)
        if result is None:
            return JsonResponse({"ok":False},status=403)
        if action in {"connect","disconnect"}:
            try:
                AuditLog.objects.create(actor=request.user,action="voice_live_"+action,
                    path=request.path,method="POST",object_type="LivePilotCall",object_id=params["call_id"])
            except Exception:
                if action=="connect":
                    # Do not expose a manager credential if access could not be audited.
                    try:
                        relay_request("disconnect",{"call_id":params["call_id"],
                            "manager":params["manager"],"key":result["result"]["manager_key"]})
                    except Exception:
                        pass # relay lease expires within five seconds
                return JsonResponse({"ok":False},status=503)
        return JsonResponse(result)
    except (ValueError,TypeError,KeyError,UnicodeDecodeError):
        return JsonResponse({"ok":False},status=400)
    except (OSError,http.client.HTTPException):
        return JsonResponse({"ok":False},status=503)
