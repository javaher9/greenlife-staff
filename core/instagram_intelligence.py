"""Executive-only Instagram intelligence. Reports are evidence, not live-job claims."""
import json
import os
import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from .instagram_growth_room import GROWTH_HANDLES

MAX_BYTES = 262144
MAX_AGE = timedelta(hours=36)
HANDLE = re.compile(r'@[A-Za-z0-9_.]{1,30}\Z')
POST_PATH = re.compile(r'/(?:p|reel|tv)/[A-Za-z0-9_-]+/?\Z')


def _timestamp(value, now):
    try:
        value = datetime.fromisoformat(value)
        if value.tzinfo is None or value > now + timedelta(minutes=2):
            return None
        return value
    except (TypeError, ValueError, OverflowError):
        return None


def _text(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ''


def _link(value):
    if not isinstance(value, str) or len(value) > 400:
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if (url.scheme == 'https' and url.netloc in ('instagram.com', 'www.instagram.com')
            and POST_PATH.fullmatch(url.path)):
        return 'https://www.instagram.com' + url.path
    return None


def _load():
    path = os.environ.get('GREENLIFE_IG_INTELLIGENCE_FILE')
    if not path:
        existing = os.environ.get('GREENLIFE_IG_GROWTH_FILE')
        path = existing + '.intelligence.json' if existing else None
    if not path:
        return {}
    try:
        with open(path, encoding='utf-8') as source:
            raw = source.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return {}
        payload = json.loads(raw)
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def _section(payload, kind, now):
    report = payload.get(kind)
    empty = {'state': 'missing', 'checked_at': None, 'items': []}
    if not isinstance(report, dict):
        return empty
    checked = _timestamp(report.get('checked_at'), now)
    if checked is None or not isinstance(report.get('items'), list):
        return empty
    rows = []
    seen = set()
    for item in report['items'][:120]:
        if not isinstance(item, dict):
            continue
        handle = _text(item.get('handle'), 31).lower()
        title = _text(item.get('title'), 160)
        summary = _text(item.get('summary'), 700)
        link = _link(item.get('url'))
        if not (title and summary and link and HANDLE.fullmatch(handle)):
            continue
        if kind == 'ideas':
            if handle not in GROWTH_HANDLES:
                continue
            cta = _text(item.get('cta'), 220)
            if not cta:
                continue
            key = (handle, title)
        else:
            if handle in GROWTH_HANDLES and kind == 'competitors':
                continue
            published = _timestamp(item.get('published_at'), now)
            if published is None or published > checked + timedelta(minutes=2):
                continue
            if kind in ('trends', 'own_reels') and now - published > timedelta(days=14):
                continue
            if kind == 'own_reels' and handle not in GROWTH_HANDLES:
                continue
            key = link.rstrip('/')
        if key in seen:
            continue
        seen.add(key)
        row = {'handle': handle, 'title': title, 'summary': summary, 'url': link}
        if kind == 'ideas':
            row['cta'] = cta
        else:
            row['published_at'] = published.isoformat()
            row['stats'] = {label: item[key] for key, label in (
                ('views', 'بازدید'), ('likes', 'لایک'), ('comments', 'کامنت'),
                ('saves', 'ذخیره'), ('shares', 'اشتراک'))
                if type(item.get(key)) is int and 0 <= item[key] <= 9007199254740991}
        rows.append(row)
        if len(rows) == 60:
            break
    if not rows:
        return empty
    return {'state': 'fresh' if now - checked <= MAX_AGE else 'stale',
            'checked_at': checked.isoformat(), 'items': rows}


def intelligence_snapshot(now, growth_reports):
    payload = _load()
    accounts = []
    for handle in sorted(GROWTH_HANDLES):
        report = growth_reports.get(handle)
        accounts.append({'handle': handle, 'report': report})
    return {
        'competitors': _section(payload, 'competitors', now),
        'trends': _section(payload, 'trends', now),
        'ideas': _section(payload, 'ideas', now),
        'own_reels': _section(payload, 'own_reels', now),
        'profile': {
            'accounts': accounts,
            'fresh_count': sum(bool(row['report'] and row['report']['fresh']) for row in accounts),
            'total': len(accounts),
        },
    }
