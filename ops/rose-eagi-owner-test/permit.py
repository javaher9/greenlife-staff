"""Owner-only, expiring, single-use test authorization BEFORE live telephony.

This module never places calls. It prepares one constrained command for a
future reviewed transport, with no phone numbers embedded in source or ledger.
A failed/ambiguous attempt is consumed, never automatically retried.
"""
import hashlib
import hmac
import json
import re
import sqlite3
import time
import uuid

from runtime import ROLES

FIELDS={"id","role","phone","line","expires","test_only","record"}
TEST_MOBILE=re.compile(r"09[0-9]{9}\Z")
# 2149 is exclusively reserved for the human desk operator. Candidate
# allocations are not active unless explicitly approved in private config.
CANDIDATE_LINES={"rose":"2175","davoodi":"2184"}

def check_approved_lines(lines):
    if not isinstance(lines,dict) or any(CANDIDATE_LINES.get(role)!=line or role not in CANDIDATE_LINES for role,line in lines.items()):
        raise ValueError("unapproved voice line configuration")
    return dict(lines)

def allowed_line(p,lines):
    lines=check_approved_lines({} if lines is None else lines)
    return p.get("role") in lines and lines[p["role"]]==p.get("line")

def _serialized(p):
    return json.dumps(p,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode()

def sign(p, secret):
    if not isinstance(secret,bytes) or len(secret)<32: raise ValueError("missing signing key")
    return hmac.new(secret,_serialized(p),hashlib.sha256).hexdigest()

def _validate_expiry(expires, now):
    if type(expires) is not int or not 0<expires-now<=120:
        raise ValueError("expired or excessive lifetime")

def validate(p, signature, secret, allowed_phone, now=None, *, approved_role_lines=None):
    now=time.time() if now is None else now
    if (not isinstance(p,dict) or set(p)!=FIELDS or not isinstance(signature,str)
        or not re.fullmatch("[a-f0-9]{64}",signature)
        or not hmac.compare_digest(sign(p,secret),signature)):
        raise ValueError("invalid signature")
    if p["role"] not in ROLES or not allowed_line(p,approved_role_lines) or p["test_only"] is not True or p["record"] is not False:
        raise ValueError("not a permitted controlled rehearsal")
    if not isinstance(p["phone"],str) or not TEST_MOBILE.fullmatch(p["phone"]) or p["phone"]!=allowed_phone:
        raise ValueError("recipient is not authorized")
    _validate_expiry(p["expires"], now)
    if not isinstance(p["id"],str) or str(uuid.UUID(p["id"]))!=p["id"]:
        raise ValueError("invalid one-use request ID")
    return dict(p)

def claim_once(db_file,p,signature,secret,allowed_phone,now=None, *, approved_role_lines=None):
    """Atomically consume a signed permit, even if a subsequent call fails."""
    v=validate(p,signature,secret,allowed_phone,now,approved_role_lines=approved_role_lines)
    with sqlite3.connect(db_file,timeout=2,isolation_level=None) as con:
        con.execute("CREATE TABLE IF NOT EXISTS used (id TEXT PRIMARY KEY, expires INTEGER NOT NULL)")
        con.execute("BEGIN IMMEDIATE")
        try:
            # SQLite may have waited for a concurrent writer. An expired
            # authorization must never be returned as an active claim.
            _validate_expiry(v["expires"],time.time() if now is None else now)
            con.execute("INSERT INTO used (id, expires) VALUES (?,?)",(v["id"],v["expires"]))
        except sqlite3.IntegrityError:
            con.rollback();raise ValueError("already used") from None
        con.commit()
    return v

def command_for_verified_session(p, port, socket_id, *, all_registered, active_channels, transport_verified, assets_verified, approved_role_lines=None):
    """No runtime call until every gate is true; no dialplan or PJSIP config changes.
    Caller must first consume a validated permit via claim_once.
    """
    if all_registered is not True or type(active_channels) is not int or active_channels!=0 or transport_verified is not True or assets_verified is not True:
        raise ValueError("line or media not ready")
    if not allowed_line(p,approved_role_lines) or p["record"] is not False or p["test_only"] is not True or not TEST_MOBILE.fullmatch(p["phone"]):
        raise ValueError("invalid test-only channel")
    # Readiness checks and the handoff may outlast a one-use permit.
    _validate_expiry(p.get("expires"),time.time())
    if type(port) is not int or not 1024<=port<=65535 or str(uuid.UUID(socket_id))!=socket_id:
        raise ValueError("invalid loopback session")
    # Application invocation supports a dedicated UUID and loopback listener;
    # never hang up channels by a generic endpoint prefix.
    return f'channel originate PJSIP/{p["phone"]}@endpoint-{p["line"]} application AudioSocket {socket_id},127.0.0.1:{port}'
