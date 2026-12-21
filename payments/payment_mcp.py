"""Isolated, fail-closed MCP for payment requests. No bank or approval operations."""
import hashlib
import hmac
import json
import os
import re
from datetime import timedelta
from uuid import UUID

from django.contrib.auth.models import User
from django.core.exceptions import RequestDataTooBig
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from core.models import AuditLog, EmployeeProfile
from core.mcp import _authorized as general_mcp_authorized
from .models import PaymentEvent, PaymentRequest
from .views import RequestForm, executive

PATH = "/payments/mcp/"
PREFIX = "payment-mcp:v1:"
MAX_BODY = 16384
VERSIONS = ("2025-03-26", "2025-06-18")
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
CREATE_FIELDS = {
    "amount_toman", "description", "recipient_name", "recipient_iban",
    "priority", "idempotency_key", "confirm",
}
TOOLS = [
    {
        "name": "create_payment_request",
        "description": (
            "Register a payment request in Staff, pending human approval. "
            "Never transfers money. Show the exact amount in toman, recipient, IBAN "
            "and description to the user and obtain explicit confirmation first. "
            "Reuse the same UUID idempotency key on retry."
        ),
        "inputSchema": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "amount_toman": {"type": "integer", "minimum": 1},
                "description": {"type": "string", "minLength": 10, "maxLength": 500},
                "recipient_name": {"type": "string", "minLength": 1, "maxLength": 160},
                "recipient_iban": {"type": "string", "description": "Iranian IBAN, IR + 24 digits"},
                "priority": {"type": "string", "enum": ["urgent", "today", "normal", "low"]},
                "idempotency_key": {"type": "string", "format": "uuid"},
                "confirm": {"type": "boolean", "description": "True only after explicit user confirmation"},
            },
            "required": sorted(CREATE_FIELDS - {"priority"}),
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    },
    {
        "name": "get_payment_request_status",
        "description": "Read status of a request created through this integration only. No bank details.",
        "inputSchema": {
            "type": "object", "additionalProperties": False,
            "properties": {"request_id": {"type": "integer", "minimum": 1}},
            "required": ["request_id"],
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
]


class ToolError(Exception):
    pass


def _configuration():
    if os.getenv("PAYMENT_MCP_ENABLED") != "1":
        return None
    digest = os.getenv("PAYMENT_MCP_TOKEN_SHA256", "").lower()
    username = os.getenv("PAYMENT_MCP_SERVICE_USERNAME", "").strip()
    try:
        limit = int(os.getenv("PAYMENT_MCP_MAX_AMOUNT_TOMAN", ""))
    except ValueError:
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or not username or not 1 <= limit <= 2**63 - 1:
        return None
    return digest, username, limit


def _origin_allowed(request):
    origin = request.headers.get("Origin")
    allowed = {x.strip() for x in os.getenv("PAYMENT_MCP_ALLOWED_ORIGINS", "").split(",") if x.strip().startswith("https://")}
    return origin is None or origin in allowed


def _authorized(request, digest):
    # No session, general MCP key, alternate key header, or query-string credentials.
    header = request.headers.get("Authorization", "")
    if request.headers.get("X-Staff-API-Key") or not header.startswith("Bearer "):
        return False
    token = header[7:]
    if not 32 <= len(token) <= 512 or not token.isascii() or any(c.isspace() for c in token):
        return False
    return hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), digest) and not general_mcp_authorized(request)


def _service_actor(username, lock=False):
    users = User.objects
    profiles = EmployeeProfile.objects
    if lock:
        users = users.select_for_update()
        profiles = profiles.select_for_update()
    user = users.filter(username=username, is_active=True).first()
    if (
        user is None or user.is_superuser or user.is_staff or executive(user)
        or user.has_usable_password() or user.groups.exists() or user.user_permissions.exists()
        or hasattr(user, "public_network_member")
    ):
        return None
    profile = profiles.filter(user=user, is_active=True, role="employee", can_request_payments=True).first()
    if (
        profile is None or profile.can_execute_payments or profile.can_manage_petty_cash
        or profile.can_claim_personal_expense or profile.can_use_sales_network
        or profile.can_record_skin_care or profile.can_register_instagram_dm_lead
        or profile.can_manage_schools or profile.can_send_marketing_sms
        or profile.can_manage_call_center_groups
    ):
        return None
    return user


def normalize_iban(value):
    if not isinstance(value, str) or len(value) > 80:
        raise ToolError("Invalid Iranian IBAN.")
    iban = re.sub(r"\s+", "", value.translate(DIGITS)).upper()
    if not re.fullmatch(r"IR[0-9]{24}", iban):
        raise ToolError("Invalid Iranian IBAN.")
    rearranged = iban[4:] + "1827" + iban[2:4]  # I=18, R=27
    if int(rearranged) % 97 != 1:
        raise ToolError("Invalid Iranian IBAN checksum.")
    return iban


def _text(value, minimum, maximum):
    if not isinstance(value, str):
        raise ToolError("Invalid text field.")
    value = " ".join(value.split())
    if not minimum <= len(value) <= maximum or any(ord(c) < 32 for c in value):
        raise ToolError("Invalid text field length or characters.")
    return value


def _uuid(value):
    if not isinstance(value, str) or len(value) != 36:
        raise ToolError("A UUID idempotency key is required.")
    try:
        return str(UUID(value))
    except ValueError:
        raise ToolError("A UUID idempotency key is required.") from None


def _audit(actor, action, item, **metadata):
    AuditLog.objects.create(
        actor=actor, action=action, path=PATH, method="POST",
        object_type="PaymentRequest", object_id=str(item.pk),
        summary="Payment MCP: " + action, metadata=metadata,
    )


def _status(item, replayed=False):
    return {
        "request_id": item.pk, "amount_toman": item.amount_toman,
        "state": "removed" if item.deleted_at else item.state,
        "replayed": replayed,
        "bank_transfer_performed_by_mcp": False,
    }


def _created_events(actor):
    return PaymentEvent.objects.filter(actor=actor, action="created", notes__startswith=PREFIX)


def _create(actor, args, limit):
    if set(args) - CREATE_FIELDS or not (CREATE_FIELDS - {"priority"}) <= set(args):
        raise ToolError("Invalid or missing request fields.")
    if args["confirm"] is not True:
        raise ToolError("Explicit user confirmation is required.")
    amount = args["amount_toman"]
    if type(amount) is not int or not 1 <= amount <= limit:
        raise ToolError("Amount must be a positive integer in toman within the configured limit.")
    key = _uuid(args["idempotency_key"])
    priority = args.get("priority", "normal")
    if not isinstance(priority, str) or priority not in dict(PaymentRequest.PRIORITIES):
        raise ToolError("Invalid priority.")
    data = {
        "kind": "payment", "amount_toman": amount,
        "description": _text(args["description"], 10, 500),
        "recipient_name": _text(args["recipient_name"], 1, 160),
        "recipient_iban": normalize_iban(args["recipient_iban"]),
        "recipient_card": "", "category": "unspecified", "cost_owner": "unspecified",
    }
    # Caller holds a database row lock on the dedicated service user. All MCP
    # creates for that identity serialize, including concurrent retries.
    fingerprint = hashlib.sha256(
        json.dumps({**data, "priority": priority}, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    key_prefix = PREFIX + key + ":"
    existing = _created_events(actor).filter(notes__startswith=key_prefix).first()
    if existing:
        if existing.notes != key_prefix + fingerprint:
            raise ToolError("Idempotency key was already used for different request data.")
        item = PaymentRequest.all_objects.get(pk=existing.payment_id)
        _audit(actor, "payment_mcp_replay", item)
        return _status(item, replayed=True)
    # A fresh UUID must not bypass duplicate detection for identical requests
    # in the last 24 hours, including soft-deleted requests.
    if _created_events(actor).filter(
        notes__endswith=":" + fingerprint, created_at__gte=timezone.now() - timedelta(hours=24)
    ).exists():
        raise ToolError("Identical request recently registered; use the original idempotency key.")
    form = RequestForm(data)
    if not form.is_valid():
        raise ToolError("Payment request did not pass Staff validation.")
    item = form.save(commit=False)
    item.requester = actor
    item.branch = actor.profile.branch
    item.priority = priority
    item.state = "pending"
    # Deliberately no assignee, approval, receipt, or execution fields.
    item.save()
    PaymentEvent.objects.create(payment=item, actor=actor, action="created", notes=key_prefix + fingerprint)
    _audit(actor, "payment_mcp_create", item, state="pending")
    return _status(item)


def _get_status(actor, args):
    if set(args) != {"request_id"} or type(args["request_id"]) is not int or not 1 <= args["request_id"] <= 2**63 - 1:
        raise ToolError("Invalid request ID.")
    item = PaymentRequest.all_objects.filter(
        pk=args["request_id"], requester=actor, kind="payment",
        pk__in=_created_events(actor).values("payment_id"),
    ).first()
    if item is None:
        raise ToolError("Request not found.")
    _audit(actor, "payment_mcp_status", item)
    return _status(item)


def _response(payload, status=200):
    response = JsonResponse(payload, status=status)
    response["Cache-Control"] = "no-store, private"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _rpc(request_id, result=None, error=None):
    payload = {"jsonrpc": "2.0", "id": request_id}
    if error is None:
        payload["result"] = result
    else:
        payload["error"] = {"code": error[0], "message": error[1]}
    return _response(payload)


def _tool_result(data, error=False):
    return {
        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
        "isError": error,
    }


@csrf_exempt  # Dedicated bearer auth only; never authenticates using cookies.
def payment_mcp(request):
    config = _configuration()
    if config is None:
        return _response({"error": "Payment MCP disabled"}, 503)
    digest, username, limit = config
    if not request.is_secure() or not _origin_allowed(request):
        return _response({"error": "Forbidden"}, 403)
    if not _authorized(request, digest):
        response = _response({"error": "Unauthorized"}, 401)
        response["WWW-Authenticate"] = 'Bearer realm="greenlife-payment-mcp"'
        return response
    if _service_actor(username) is None:
        return _response({"error": "Forbidden"}, 403)
    if request.method != "POST":
        response = _response({"error": "Method not allowed"}, 405)
        response["Allow"] = "POST"
        return response
    if request.content_type != "application/json":
        return _response({"error": "JSON required"}, 415)
    if request.headers.get("MCP-Protocol-Version", VERSIONS[0]) not in VERSIONS:
        return _response({"error": "Unsupported protocol version"}, 400)
    try:
        if int(request.META.get("CONTENT_LENGTH") or 0) > MAX_BODY:
            return _response({"error": "Request too large"}, 413)
        body = request.body
        if len(body) > MAX_BODY:
            return _response({"error": "Request too large"}, 413)
        message = json.loads(body)
    except RequestDataTooBig:
        return _response({"error": "Request too large"}, 413)
    except (ValueError, UnicodeError, RecursionError):
        return _rpc(None, error=(-32700, "Invalid JSON"))
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return _rpc(None, error=(-32600, "Invalid request"))
    method = message["method"]
    request_id = message.get("id")
    if "id" not in message:
        if method in ("notifications/initialized", "notifications/cancelled"):
            return HttpResponse(status=202)
        return _response({"error": "Request ID required"}, 400)
    if type(request_id) not in (str, int):
        return _rpc(None, error=(-32600, "Invalid request ID"))
    params = message.get("params", {})
    if not isinstance(params, dict):
        return _rpc(request_id, error=(-32602, "Invalid parameters"))
    if method == "initialize":
        version = params.get("protocolVersion")
        return _rpc(request_id, {
            "protocolVersion": version if version in VERSIONS else VERSIONS[-1],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "greenlife-payment-mcp", "version": "1.0.0"},
            "instructions": "Only pending payment requests; human approval and payment remain in Staff.",
        })
    if method == "ping":
        return _rpc(request_id, {})
    if method == "tools/list":
        return _rpc(request_id, {"tools": TOOLS})
    if method != "tools/call":
        return _rpc(request_id, error=(-32601, "Method not found"))
    name = params.get("name")
    args = params.get("arguments", {})
    if not isinstance(args, dict) or name not in ("create_payment_request", "get_payment_request_status"):
        return _rpc(request_id, error=(-32602, "Unknown tool or invalid arguments"))
    try:
        with transaction.atomic():
            actor = _service_actor(username, lock=True)
            if actor is None:
                return _response({"error": "Forbidden"}, 403)
            result = _create(actor, args, limit) if name == "create_payment_request" else _get_status(actor, args)
        return _rpc(request_id, _tool_result(result))
    except ToolError as exc:
        return _rpc(request_id, _tool_result({"error": str(exc)}, error=True))
