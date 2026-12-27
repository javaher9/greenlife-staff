"""Fail-closed one-click PBX pilot for Banafshe and DID 40332149 only.

No automatic calls, no recording, no general-purpose AMI endpoint. A verified
private PBX operator must provision the dedicated dialplan and scoped AMI
account before setting the environment configuration. Initially only
explicitly configured clinic-owned test numbers can be dialled.
"""
from dataclasses import dataclass, field
from datetime import timedelta
import hashlib
import hmac
import json
import socket
import time
import os
import re
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from django.utils import timezone

from .call_center_identity import call_center_display_name
from .call_plaque import lead_do_not_contact
from .models import AuditLog, ReferralLead, normalize_lead_phone
from .phone_supervision import _open_ami, _PBXUnavailable

DID = "40332149"
CONTEXT = "greenlife-oneclick-2149"
AUDIT = "phone_oneclick_pilot"
DESK_SOCKET = "/run/greenlife-oneclick-2149/control.sock"


class PilotError(Exception):
    def __init__(self, code, message, status):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclass(frozen=True)
class PilotConfig:
    host: str
    port: int
    username: str = field(repr=False)
    secret: str = field(repr=False)
    ca_file: str | None
    operator_id: int
    operator_username: str
    extension: str
    allowed: frozenset[str]


@dataclass(frozen=True)
class DeskConfig:
    operator_id: int
    operator_username: str
    mode: str
    token: str = field(repr=False)
    allowed: frozenset[str]
    extension: str = "62149"


def _desk_config(raw):
    try:
        c=json.loads(raw)
        if (c.get("enabled") is not True or c.get("line")!=DID
            or c.get("mode") not in ("test","live")
            or type(c["operator_id"]) is not int or c["operator_id"]<=0
            or not re.fullmatch(r"[A-Za-z0-9_.@+-]{1,150}",c["operator_username"])
            or not re.fullmatch(r"[a-f0-9]{64}",c["token"])):
            return None
        phones=c.get("test_phone_numbers",[])
        if not isinstance(phones,list):return None
        allowed=frozenset(_phone(n) for n in phones)
        if c["mode"]=="test" and (not 1<=len(phones)<=2 or "" in allowed or len(allowed)!=len(phones)):
            return None
        if c["mode"]=="live" and phones:return None
        return DeskConfig(c["operator_id"],c["operator_username"],c["mode"],c["token"],allowed)
    except (ValueError,KeyError,TypeError,AttributeError):
        return None


def _phone(value):
    if not isinstance(value, str) or not re.fullmatch(r"[+0-9۰-۹٠-٩ ()-]{7,30}",value):
        return ""
    number=normalize_lead_phone(value)
    return number if re.fullmatch(r"09[0-9]{9}",number) else ""


def config():
    desk=os.environ.get("GREENLIFE_ONECLICK_BANAFSHE_SOCKET","")
    if desk:
        # Never fall back to another transport on an invalid desk configuration.
        return _desk_config(desk)
    raw=os.environ.get("GREENLIFE_ONECLICK_BANAFSHE_AMI","")
    if not raw:
        return None
    try:
        c=json.loads(raw)
        phones=c["test_phone_numbers"]
        allowed=frozenset(_phone(n) for n in phones)
        if (c.get("enabled") is not True or c.get("line")!=DID
            or c.get("mode")!="test"
            or not isinstance(phones,list) or not 1<=len(phones)<=2
            or "" in allowed or len(allowed)!=len(phones)
            or type(c["operator_id"]) is not int or c["operator_id"]<=0
            or not re.fullmatch(r"[A-Za-z0-9_.@+-]{1,150}",c["operator_username"])
            or not re.fullmatch(r"[0-9]{2,6}",c["extension"])
            or not re.fullmatch(r"[A-Za-z0-9.:-]{1,253}",c["host"])
            or type(c.get("port",5039)) is not int or not 0<c.get("port",5039)<=65535
            or not re.fullmatch(r"[ -~]{1,120}",c["username"])
            or not re.fullmatch(r"[ -~]{1,250}",c["secret"])
            or (c.get("ca_file") is not None and not isinstance(c["ca_file"],str))):
            return None
        return PilotConfig(c["host"],c.get("port",5039),c["username"],c["secret"],
                           c.get("ca_file"),c["operator_id"],c["operator_username"],c["extension"],allowed)
    except (ValueError,KeyError,TypeError,AttributeError):
        return None


def _authorized(user, pilot):
    p=getattr(user,"profile",None)
    return bool(pilot and user.is_authenticated and user.is_active and not user.is_superuser
                and p and p.is_active and p.role=="call_center"
                and user.pk==pilot.operator_id and user.get_username()==pilot.operator_username
                and call_center_display_name(user)=="بنفشه")


def _eligible(lead,pilot):
    return (bool(_phone(lead.phone)) and ((isinstance(pilot,DeskConfig) and pilot.mode=="live") or _phone(lead.phone) in pilot.allowed)
            and lead.status!="lost" and lead.contact_result not in ("not_interested","wrong_number","sale_lost")
            and not lead_do_not_contact(lead))


def pilot_info(user,lead):
    pilot=config()
    if not _authorized(user,pilot) or lead.assigned_to_id!=user.profile.pk or not _eligible(lead,pilot):
        return None
    return {"phone":_phone(lead.phone),"line":DID}


def _reserve(user, lead_id, supplied, request_id, pilot):
    try:
        with transaction.atomic():
            # Serialize duplicate submissions from the same account across
            # tabs and devices, and check current ownership/opt-out again.
            current=get_user_model().objects.select_for_update().get(pk=user.pk)
            if not _authorized(current,pilot):
                raise PilotError("disabled","حساب برای تماس آزمایشی فعال نیست.",403)
            lead=ReferralLead.objects.select_for_update().filter(pk=lead_id,assigned_to_id=user.profile.pk).first()
            if not lead or not _eligible(lead,pilot) or _phone(supplied)!=_phone(lead.phone):
                raise PilotError("not_allowed","تماس آزمایشی برای این پرونده مجاز نیست.",403)
            if AuditLog.objects.filter(actor=user,action=AUDIT,metadata__request_id=request_id).exists():
                raise PilotError("duplicate","این درخواست قبلاً ثبت شده؛ داخلی را بررسی کنید.",409)
            if AuditLog.objects.filter(actor=user,action=AUDIT,created_at__gte=timezone.now()-timedelta(seconds=60)).exists():
                raise PilotError("busy","یک درخواست تماس آزمایشی اخیراً ثبت شده؛ داخلی را بررسی کنید.",409)
            row=AuditLog.objects.create(actor=user,action=AUDIT,path="/call-center/one-click-pilot/",
                method="POST",object_type="referral_lead",object_id=str(lead.pk),
                summary="درخواست تماس آزمایشی بنفشه",metadata={"request_id":request_id,"line":DID,"phase":"reserved"})
            return _phone(lead.phone),row.pk
    except DatabaseError:
        raise PilotError("audit_unavailable","ثبت امن درخواست تماس در دسترس نیست.",503) from None


def _desk_start(pilot,number,request_id):
    payload={"phone":number,"request_id":request_id,"expires":int(time.time())+15,"mode":pilot.mode}
    raw=json.dumps(payload,sort_keys=True,separators=(",",":")).encode("ascii")
    auth=hmac.new(bytes.fromhex(pilot.token),raw,hashlib.sha256).hexdigest()
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
            conn.settimeout(5)
            conn.connect(DESK_SOCKET)
            conn.sendall(json.dumps({"payload":payload,"auth":auth},separators=(",",":")).encode("ascii")+b"\n")
            with conn.makefile("rb") as f:line=f.readline(1025)
            if len(line)>1024 or not line.endswith(b"\n") or json.loads(line)!={"status":"queued"}:
                raise _PBXUnavailable
    except (OSError,ValueError,UnicodeError):
        raise _PBXUnavailable from None


def start_pilot(user,lead_id,supplied,request_id):
    pilot=config()
    if not _authorized(user,pilot):
        raise PilotError("disabled","تماس یک‌کلیکی آزمایشی برای این حساب فعال نیست.",403)
    try:
        request_id=str(UUID(str(request_id)))
    except (TypeError,ValueError,AttributeError):
        raise PilotError("invalid","شناسه درخواست معتبر نیست.",400) from None
    number,audit_id=_reserve(user,lead_id,supplied,request_id,pilot)
    try:
        # Only the fixed private TLS transport is reused. The pilot has
        # distinct credentials, extension and dedicated outbound context.
        # The PBX context MUST enforce the one trunk and test allowlist.
        if isinstance(pilot,DeskConfig):
            _desk_start(pilot,number,request_id)
        else:
            with _open_ami(pilot) as ami:
                ami.command("Originate",Channel="PJSIP/"+pilot.extension,Context=CONTEXT,
                            Exten=number,Priority="1",CallerID="GreenLife <021"+DID+">",
                            Timeout="18000",Async="true",Account=CONTEXT)
    except _PBXUnavailable:
        # A lost response might mean accepted by PBX: never retry
        # automatically or fall back to tel after this click.
        AuditLog.objects.filter(pk=audit_id).update(metadata={"request_id":request_id,"line":DID,"phase":"uncertain"})
        raise PilotError("unconfirmed","مرکز تلفن نتیجه را تأیید نکرد؛ قبل از تلاش مجدد داخلی را بررسی کنید.",503) from None
    AuditLog.objects.filter(pk=audit_id).update(metadata={"request_id":request_id,"line":DID,"phase":"accepted"})
    return {"ok":True,"status":"queued","message":"درخواست تماس به داخلی بنفشه ارسال شد؛ منتظر زنگ داخلی باشید."}
