"""Bounded homepage check for the management room. No user-provided URLs."""
from html.parser import HTMLParser
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.error import HTTPError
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


def probe():
    from django.core.cache import cache
    from django.utils import timezone
    key = 'agents:seo:home:v1'
    result = cache.get(key)
    if result is not None:
        return result
    if not cache.add(key + ':lock', True, 12):
        return {'state': 'busy'}
    try:
        req = Request(HOME, headers={'User-Agent': 'GreenLifeStaffSEO/1.0'})
        with build_opener(NoRedirect()).open(req, timeout=4) as response:
            raw = response.read(2097153)
            if response.status != 200 or len(raw) > 2097152 or response.headers.get_content_type() != 'text/html':
                raise ValueError()
            issues = inspect_home(raw.decode('utf-8', 'replace'),
                                  ','.join(response.headers.get_all('X-Robots-Tag', [])))
            result = {'state': 'warning' if issues else 'ok', 'issues': issues}
    except HTTPError as exc:
        result = {'state': 'error', 'code': exc.code}
    except (OSError, HTTPException, ValueError):
        result = {'state': 'error'}
    result['checked'] = timezone.now().isoformat()
    cache.set(key, result, 60 if result['state'] == 'error' else 300)
    return result
