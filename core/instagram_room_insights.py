"""Read aggregate, timestamped Instagram insights; never expose credentials."""
import json
import os
from datetime import datetime, timedelta

METRICS = (
    'followers', 'follows', 'unfollows', 'views', 'reach', 'profile_views',
    'link_taps', 'likes', 'comments', 'shares', 'saves', 'interactions',
    'story_views', 'active_stories',
)
MAX_AGE = timedelta(hours=2)
MAX_BYTES = 131072


def count(value):
    return value if type(value) is int and value >= 0 else None


def read_snapshot(now):
    path = os.environ.get('GREENLIFE_IG_INSIGHTS_FILE')
    if not path:
        return {}
    try:
        with open(path, encoding='utf-8') as file:
            raw = file.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return {}
        records = json.loads(raw)
    except (OSError, UnicodeError, ValueError):
        return {}
    if not isinstance(records, dict):
        return {}
    result = {}
    for handle, entry in records.items():
        if not isinstance(entry, dict):
            continue
        try:
            checked = datetime.fromisoformat(entry['checked_at'])
            age = now - checked
            since = datetime.fromisoformat(entry['since'])
            until = datetime.fromisoformat(entry['until'])
            if until <= since or until > now + timedelta(minutes=2):
                continue
        except (TypeError, ValueError, KeyError, OverflowError):
            continue
        if age < -timedelta(minutes=2):
            continue
        metrics = {key: count(entry.get(key)) for key in METRICS}
        result[handle.lstrip('@').casefold()] = {
            'checked_at': checked.isoformat(),
            'since': since.date().isoformat(),
            'until': (until.date() - timedelta(days=1)).isoformat(),
            'stale': age > MAX_AGE,
            'metrics': metrics,
        }
    return result


def account_insights(handle, observations):
    return observations.get(handle.lstrip('@').casefold(), {
        'checked_at': None, 'since': None, 'until': None, 'stale': False,
        'metrics': {key: None for key in METRICS},
    })
