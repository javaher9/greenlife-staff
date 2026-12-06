"""Collect Meta account insights outside HTTP requests (schedule on Staff server)."""
import http.client
import json
import os
import re
import tempfile
from datetime import timedelta
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.animated_channel_details import HANDLES
from core.credential_security import decrypt_secret
from core.instagram_api_views import _NoRedirects
from core.instagram_room_insights import count
from core.models import InstagramIntegrationSettings

BASE = 'https://graph.instagram.com/v27.0'
ALLOWED = {h.lstrip('@').casefold() for h in HANDLES}


def graph(token, path, **params):
    if not re.fullmatch(r'/\d+(?:/insights|/stories)?|/me', path):
        return None
    try:
        req = Request(BASE + path + '?' + urlencode(params),
                      headers={'Accept': 'application/json', 'Authorization': 'Bearer ' + token})
        with build_opener(_NoRedirects()).open(req, timeout=8) as response:
            payload = json.load(response)
        return payload if isinstance(payload, dict) and 'error' not in payload else None
    except (OSError, ValueError, http.client.HTTPException):
        # Never echo exception details, URLs or credentials to logs.
        return None


def total(payload):
    if not isinstance(payload, dict):
        return None
    rows = payload.get('data')
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return None
    value = rows[0].get('total_value')
    return value if isinstance(value, dict) else None


def collect(token, expected, now):
    profile = graph(token, '/me', fields='user_id,username,followers_count')
    if not profile or str(profile.get('username', '')).casefold() != expected:
        return None
    uid = str(profile.get('user_id') or profile.get('id') or '')
    if not re.fullmatch(r'\d+', uid):
        return None
    until = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=2)
    since = until - timedelta(days=7)
    params = dict(period='day', metric_type='total_value', since=int(since.timestamp()),
                  until=int(until.timestamp()))
    result = dict(checked_at=now.isoformat(), since=since.isoformat(), until=until.isoformat(),
                  followers=count(profile.get('followers_count')))
    for key, metric in (
        ('views', 'views'), ('reach', 'reach'), ('profile_views', 'profile_views'),
        ('link_taps', 'profile_links_taps'), ('likes', 'likes'), ('comments', 'comments'),
        ('shares', 'shares'), ('saves', 'saves'), ('interactions', 'total_interactions'),
    ):
        value = total(graph(token, '/' + uid + '/insights', metric=metric, **params))
        result[key] = count(value.get('value')) if value else None
    flow = total(graph(token, '/' + uid + '/insights', metric='follows_and_unfollows',
                       breakdown='follow_type', **params))
    if flow:
        for breakdown in flow.get('breakdowns', []):
            if breakdown.get('dimension_keys') != ['follow_type']:
                continue
            for row in breakdown.get('results', []):
                dims = row.get('dimension_values', [])
                if len(dims) == 1:
                    key = {'FOLLOWER': 'follows', 'FOLLOW': 'follows', 'UNFOLLOWER': 'unfollows',
                           'UNFOLLOW': 'unfollows'}.get(str(dims[0]).upper())
                    if key:
                        result[key] = count(row.get('value'))
    stories = graph(token, '/' + uid + '/stories', fields='id', limit=100)
    if stories is not None and isinstance(stories.get('data'), list) and not stories.get('paging', {}).get('next'):
        values = []
        for item in stories['data']:
            sid = str(item.get('id', ''))
            if not re.fullmatch(r'\d+', sid):
                values.append(None)
                continue
            payload = graph(token, '/' + sid + '/insights', metric='views')
            rows = (payload or {}).get('data', [])
            value = None
            if len(rows) == 1:
                v = rows[0].get('values', [])
                if len(v) == 1:
                    value = count(v[0].get('value'))
                if value is None:
                    value = count(rows[0].get('total_value', {}).get('value'))
            values.append(value)
        result['active_stories'] = len(values)
        result['story_views'] = sum(values) if all(v is not None for v in values) else None
    return result


class Command(BaseCommand):
    help = 'Read Meta insights for authorized Instagram handles and atomically save aggregate values.'

    def handle(self, *args, **options):
        path = os.environ.get('GREENLIFE_IG_INSIGHTS_FILE')
        if not path:
            raise CommandError('GREENLIFE_IG_INSIGHTS_FILE is not configured.')
        accounts = {}
        now = timezone.localtime()
        config = InstagramIntegrationSettings.objects.filter(pk=1, is_enabled=True).first()
        if config and config.is_connected and (not config.token_expires_at or config.token_expires_at > now):
            handle = config.username.lstrip('@').casefold()
            if handle in ALLOWED:
                token = decrypt_secret(config.access_token_cipher)
                if token:
                    accounts[handle] = token
        # Optional additional Instagram Login tokens in an owner-only server file.
        credentials = os.environ.get('GREENLIFE_IG_INSIGHTS_ACCOUNTS_FILE')
        if credentials:
            try:
                if os.stat(credentials).st_mode & 0o077:
                    raise ValueError()
                with open(credentials, encoding='utf-8') as file:
                    extra = json.load(file)
                if not isinstance(extra, dict):
                    raise ValueError()
                for handle, token in extra.items():
                    handle = handle.lstrip('@').casefold()
                    if handle in ALLOWED and isinstance(token, str) and token:
                        accounts.setdefault(handle, token)
            except (OSError, ValueError):
                raise CommandError('Additional account file is unavailable or insecure.')
        if not accounts:
            raise CommandError('No authorized Instagram account configured.')
        records = {}
        for handle, token in accounts.items():
            record = collect(token, handle, now)
            if record is not None:
                records[handle] = record
        if not records:
            raise CommandError('No verified Instagram profile returned; existing snapshot retained.')
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=os.path.dirname(os.path.abspath(path)),
                                             delete=False) as file:
                tmp = file.name
                json.dump(records, file, ensure_ascii=False)
            os.replace(tmp, path)
        finally:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
        self.stdout.write(f'Instagram profiles verified: {len(records)}/{len(accounts)}; individual unavailable metrics remain null.')
