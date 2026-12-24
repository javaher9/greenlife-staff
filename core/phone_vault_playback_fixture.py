"""Synthetic-only authenticated Staff playback fixture for encrypted Opus.
Not registered in core.urls. No real file, DB recording, production key or
public endpoint is provisioned. Tests mount it under an isolated URLconf.
"""
import re
from types import SimpleNamespace
from django.conf import settings
from django.contrib.auth import get_user,SESSION_KEY
from django.http import HttpResponse,Http404
from django.core.exceptions import PermissionDenied
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from .phone_assistant_desk_views import _owner

def _fixture_enabled():
    return getattr(settings,"GL_SYNTHETIC_VAULT_FIXTURE",False) is True

def synthetic_owner_policy(actor,call_uuid,operation,owner):
    """Server-created actor; independently resolve authenticated session/current role."""
    if not _fixture_enabled() or operation!="read" or actor.subject!=owner:return False
    try:
        session=actor.session_handle
        if not session.session_key or str(session.get(SESSION_KEY))!=owner:return False
        user=get_user(SimpleNamespace(session=session))
        return str(user.pk)==owner and _owner(user)
    except Exception:return False

def _range(value,size):
    if not value:return 0,size-1,200
    m=re.fullmatch(r"bytes=([0-9]{0,12})-([0-9]{0,12})",value)
    if not m or not any(m.groups()):return None
    first,last=m.groups()
    if first:
        start=int(first);end=min(size-1,int(last)) if last else size-1
    else:
        if int(last)<=0:return None
        start=max(0,size-int(last));end=size-1
    return (start,end,206) if 0<=start<=end<size else None

def make_synthetic_playback(vault,*,mode="disabled"):
    if mode!="synthetic" or not _fixture_enabled():raise ValueError("synthetic fixture unavailable")
    from recording_vault_v2 import AuthenticatedOwner,AccessDenied
    @require_safe
    @never_cache
    def playback(request,call_uuid):
        # Never use query/body owner IDs, header roles or caller-supplied path.
        if not _fixture_enabled() or not _owner(request.user):raise PermissionDenied
        if not request.session.session_key or str(request.session.get(SESSION_KEY))!=str(request.user.pk):
            raise PermissionDenied
        actor=AuthenticatedOwner(str(request.user.pk),request.session)
        try:data=vault.read(actor,call_uuid)
        except AccessDenied:raise Http404 from None
        if type(data)is not bytes or not data.startswith(b"OggS"):raise Http404
        result=_range(request.headers.get("Range",""),len(data))
        headers={"Cache-Control":"private, no-store","Accept-Ranges":"bytes","X-Content-Type-Options":"nosniff"}
        if result is None:
            headers["Content-Range"]=f"bytes */{len(data)}"
            return HttpResponse(status=416,headers=headers)
        start,end,status=result
        headers["Content-Length"]=str(end-start+1)
        if status==206:headers["Content-Range"]=f"bytes {start}-{end}/{len(data)}"
        headers["Content-Disposition"]="inline"
        return HttpResponse(data[start:end+1] if request.method=="GET" else b"",status=status,content_type="audio/ogg",headers=headers)
    return playback
