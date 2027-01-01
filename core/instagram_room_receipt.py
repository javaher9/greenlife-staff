"""Signed, status-only receipt from the connection checker."""
import json
from datetime import datetime, timedelta, timezone as dt_timezone

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from django.db import transaction
from django.http import JsonResponse, UnreadablePostError
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .animated_channel_details import HANDLES
from .models import InstagramRoomSnapshot

PUBLIC_KEY = bytes.fromhex('21653a43c992afe14bcadcb2ae97df65241e7357b694f50604e1172ec76b5eda')
CONTEXT = b'greenlife:instagram-room:v1\0'
MAX_BODY = 4096
OWN_HANDLES = frozenset(key.lstrip('@').casefold() for key in HANDLES)
RESULTS = frozenset(('read_ok', 'auth_failed', 'unverified'))


def decode_receipt(body, signature, now, public_key=PUBLIC_KEY):
    if len(body) > MAX_BODY or len(signature) != 128:
        raise ValueError('invalid envelope')
    Ed25519PublicKey.from_public_bytes(public_key).verify(bytes.fromhex(signature), CONTEXT + body)
    value = json.loads(body)
    if not isinstance(value, dict) or value.keys() != {'checked_at', 'accounts'}:
        raise ValueError('invalid envelope')
    stamp = datetime.fromisoformat(value['checked_at'])
    if stamp.utcoffset() is None or not now - timedelta(minutes=5) <= stamp <= now + timedelta(minutes=1):
        raise ValueError('receipt expired')
    accounts = value['accounts']
    if not isinstance(accounts, dict) or accounts.keys() not in (OWN_HANDLES, OWN_HANDLES - {'greenlife.bees'}):
        raise ValueError('unrecognized roster')
    if any(not isinstance(result, str) or result not in RESULTS for result in accounts.values()):
        raise ValueError('unrecognized status')
    return stamp.astimezone(dt_timezone.utc), accounts


@csrf_exempt  # Non-browser writer authenticates every request with its Ed25519 key.
@require_POST
def ingest(request):
    signature = request.headers.get('X-Greenlife-Room-Signature', '')
    if len(signature) != 128:
        return JsonResponse({'ok': False}, status=403)
    if request.content_type != 'application/json':
        return JsonResponse({'ok': False}, status=415)
    try:
        length = int(request.META.get('CONTENT_LENGTH') or 0)
        if not 0 < length <= MAX_BODY:
            return JsonResponse({'ok': False}, status=413)
        stamp, accounts = decode_receipt(request.read(MAX_BODY + 1), signature, timezone.now())
    except InvalidSignature:
        return JsonResponse({'ok': False}, status=403)
    except (ValueError, TypeError, OverflowError, UnreadablePostError):
        return JsonResponse({'ok': False}, status=400)
    with transaction.atomic():
        row, created = InstagramRoomSnapshot.objects.select_for_update().get_or_create(
            pk=1, defaults={'checked_at': stamp, 'accounts': accounts},
        )
        if not created and stamp > row.checked_at:
            row.checked_at = stamp
            row.accounts = accounts
            row.save(update_fields=('checked_at', 'accounts'))
        return JsonResponse({'ok': True, 'checked_at': row.checked_at.isoformat()})
