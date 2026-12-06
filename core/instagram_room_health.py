"""Read status-only receipts from a trusted, optional, server-local snapshot."""
import json
import os
from datetime import datetime, timedelta

MAX_AGE = timedelta(minutes=35)
FUTURE_SKEW = timedelta(minutes=2)
MAX_BYTES = 32768


def _file_snapshot(now):
    path = os.environ.get('GREENLIFE_IG_HEALTH_FILE')
    if not path:
        return {}
    try:
        with open(path, encoding='utf-8') as snapshot:
            raw = snapshot.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return {}
        accounts = json.loads(raw)
    except (OSError, UnicodeError, ValueError):
        return {}
    if not isinstance(accounts, dict):
        return {}
    out = {}
    for handle, record in accounts.items():
        if not isinstance(record, dict):
            continue
        try:
            checked = datetime.fromisoformat(record['checked_at'])
            age = now - checked
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
        if age < -FUTURE_SKEW:
            continue
        result = record.get('result')
        if result not in ('read_ok', 'auth_failed', 'unverified'):
            continue
        if age > MAX_AGE:
            result = 'stale'
        out[handle.lstrip('@').casefold()] = (
            result, checked.isoformat()
        )
    return out


def health_snapshot(now):
    from .models import InstagramRoomSnapshot

    observations = _file_snapshot(now)
    snapshot = InstagramRoomSnapshot.objects.filter(pk=1).first()
    if snapshot and snapshot.checked_at <= now + FUTURE_SKEW:
        checked_at = snapshot.checked_at.isoformat()
        stale = now - snapshot.checked_at > MAX_AGE
        for handle, result in snapshot.accounts.items():
            if result not in ('read_ok', 'auth_failed', 'unverified'):
                continue
            prior = observations.get(handle)
            if prior and datetime.fromisoformat(prior[1]) > snapshot.checked_at:
                continue
            observations[handle] = ('stale' if stale else result, checked_at)
    return observations


def instagram_badge(handle, observations, native_status=None):
    result, checked_at = observations.get(handle.lstrip('@').casefold(), ('unverified', None))
    state, label = {
        'read_ok': ('healthy', 'اتصال سالم · خواندن دایرکت تأیید شد'),
        'auth_failed': ('unknown', 'نیاز به اتصال دوباره'),
        'unverified': ('unknown', native_status or 'اتصال زنده تأیید نشده'),
        'stale': ('stale', 'بررسی اتصال قدیمی شده'),
    }[result]
    return dict(health=state, health_label=label, checked_at=checked_at)
