"""Bounded homepage check for the management room. No user-provided URLs."""
from html.parser import HTMLParser
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.error import HTTPError, URLError
from socket import gaierror
from ssl import SSLError
from threading import Thread, Lock
from datetime import datetime, timezone
from time import monotonic
from http.client import HTTPException
import re

HOME = 'https://greenlifeclinics.com/'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Headings(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = set()
        self.h1 = 0
        self.inside = None
        self.blocked = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ('title', 'h1'):
            self.inside = tag
            self.h1 += int(tag == 'h1')
        if tag == 'meta':
            name = (a.get('name') or '').lower()
            value = (a.get('content') or '').strip().lower()
            if name == 'description' and value:
                self.found.add('description')
            if name in ('robots', 'googlebot') and re.search(r'\b(noindex|none)\b', value):
                self.blocked = True
        if tag == 'link' and 'canonical' in (a.get('rel') or '').lower().split():
            if (a.get('href') or '').strip().rstrip('/') == HOME.rstrip('/'):
                self.found.add('canonical')

    def handle_data(self, data):
        if self.inside and data.strip():
            self.found.add(self.inside)

    def handle_endtag(self, tag):
        if tag == self.inside:
            self.inside = None


def inspect_home(html, robots=''):
    page = Headings()
    page.feed(html)
    issues = [label for key, label in [('title', 'عنوان'), ('description', 'توضیحات'),
              ('canonical', 'نشانی اصلی'), ('h1', 'H1')] if key not in page.found]
    if page.h1 > 1 and 'H1' not in issues:
        issues.append('چند H1')
    if page.blocked or re.search(r'\b(noindex|none)\b', robots, re.I):
        issues.append('noindex')
    return issues


_running = Lock()
_KEY = 'agents:seo:home:v2'


def measure():
    try:
        req = Request(HOME, headers={'User-Agent': 'GreenLifeStaffSEO/1.1',
                                     'Accept': 'text/html', 'Accept-Encoding': 'identity'})
        end = monotonic() + 40
        with build_opener(NoRedirect()).open(req, timeout=25) as response:
            if response.status != 200:
                return {'state': 'error', 'code': response.status}
            if response.headers.get_content_type() != 'text/html':
                return {'state': 'error', 'reason': 'پاسخ غیر HTML'}
            raw = bytearray()
            while monotonic() < end:
                block = response.read1(65536)
                if not block:
                    break
                raw.extend(block)
                if len(raw) > 4194304:
                    return {'state': 'error', 'reason': 'حجم بیش از ۴ مگابایت'}
            else:
                raise TimeoutError()
            if not raw or response.length:
                return {'state': 'error', 'reason': 'پاسخ ناقص'}
            issues = inspect_home(raw.decode('utf-8', 'replace'),
                                  ','.join(response.headers.get_all('X-Robots-Tag', [])))
            return {'state': 'warning' if issues else 'ok', 'issues': issues}
    except HTTPError as exc:
        exc.close()
        return {'state': 'error', 'code': exc.code}
    except (OSError, HTTPException, ValueError) as exc:
        cause = exc.reason if isinstance(exc, URLError) else exc
        reason = ('پایان مهلت دریافت' if isinstance(cause, TimeoutError) else
                  'خطای DNS' if isinstance(cause, gaierror) else
                  'خطای TLS' if isinstance(cause, SSLError) else 'خطای ارتباط با سایت')
        return {'state': 'error', 'reason': reason}


def _refresh(cache):
    try:
        result = measure()
        result['checked'] = datetime.now(timezone.utc).isoformat()
        cache.set(_KEY, result, 60 if result['state'] == 'error' else 300)
    finally:
        cache.delete(_KEY + ':lock')


def _worker(cache):
    try:
        _refresh(cache)
    finally:
        _running.release()


def probe():
    from django.core.cache import cache
    return _start(cache)


def _start(cache):
    result = cache.get(_KEY)
    if result is not None:
        return result
    busy = {'state': 'busy'}
    if not _running.acquire(False):
        return busy
    try:
        if not cache.add(_KEY + ':lock', True, 90):
            _running.release()
            return busy
        Thread(target=_worker, args=(cache,), daemon=True).start()
    except Exception:
        _running.release()
        raise
    return busy
