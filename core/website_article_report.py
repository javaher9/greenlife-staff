"""Report consultation requests attributed to the published article catalog."""
import json
from datetime import timedelta
from functools import cache
from pathlib import Path
from unicodedata import normalize
from urllib.parse import parse_qs, quote, unquote, urlsplit

from django.db.models import Exists, OuterRef
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .all_leads_views import date_boundary, management_required
from .jalali import format_jalali
from .models import ReferralLead, VisitAppointment


ARTICLE_HOST = 'greenlifeclinics.com'
WEBSITE_FORM_NOTE = 'ورودی فرم مشاوره وب‌سایت'
FEATURED_ARTICLES = (16115, 24904)
MAX_RANGE_DAYS = 366


def article_path(path):
    return normalize('NFC', unquote(path)).rstrip('/')


@cache
def article_catalog():
    path = Path(__file__).with_name('data') / 'website_article_catalog.json'
    articles = {}
    article_ids_by_path = {}
    for post_id, title, published_path in json.loads(path.read_text(encoding='utf-8')):
        # The catalog contains decoded paths, including question marks in Persian slugs.
        article_ids_by_path[normalize('NFC', published_path).rstrip('/')] = post_id
        articles[post_id] = {
            'title': title,
            'url': f'https://{ARTICLE_HOST}{quote(published_path, safe="/")}',
        }
    return articles, article_ids_by_path


def source_article_id(source_url, articles, articles_by_path):
    try:
        url = urlsplit(source_url)
    except ValueError:
        return None
    if url.scheme not in ('http', 'https') or url.hostname not in (ARTICLE_HOST, f'www.{ARTICLE_HOST}'):
        return None
    path = article_path(url.path)
    if path:
        return articles_by_path.get(path)
    # Older WordPress links may have handed off the post ID instead of a slug.
    post_ids = parse_qs(url.query).get('p', [])
    if len(post_ids) == 1 and post_ids[0].isascii() and post_ids[0].isdecimal():
        post_id = int(post_ids[0])
        return post_id if post_id in articles else None
    return None


def report_rows(start, stop):
    articles, articles_by_path = article_catalog()
    booked = VisitAppointment.objects.filter(
        lead_id=OuterRef('pk'),
        status__in=('booked', 'arrived', 'completed'),
    )
    records = ReferralLead.objects.filter(
        referrer__user__username='lead-source-website',
        notes__startswith=WEBSITE_FORM_NOTE,
        created_at__gte=start,
        created_at__lt=stop,
    ).annotate(has_booking=Exists(booked)).order_by().values_list('source_url', 'has_booking')
    counts = {post_id: [0, 0] for post_id in FEATURED_ARTICLES}
    unclassified = [0, 0]
    for source_url, has_booking in records.iterator(chunk_size=1000):
        post_id = source_article_id(source_url, articles, articles_by_path)
        bucket = counts.setdefault(post_id, [0, 0]) if post_id is not None else unclassified
        bucket[0] += 1
        bucket[1] += int(has_booking)

    rows = [
        {
            **articles[post_id],
            'requests': requests, 'booked': appointments,
            'rate': round(appointments * 100 / requests, 1) if requests else None,
        }
        for post_id, (requests, appointments) in counts.items()
    ]
    rows.sort(key=lambda row: (-row['requests'], -row['booked'], row['title']))
    return rows, unclassified


@require_GET
@management_required
@never_cache
def website_article_report(request):
    today = timezone.localdate()
    start_label = request.GET.get('from', '').strip() or format_jalali(today - timedelta(days=7), persian_digits=False)
    end_label = request.GET.get('to', '').strip() or format_jalali(today - timedelta(days=1), persian_digits=False)
    context = {
        'start_label': start_label[:32],
        'end_label': end_label[:32],
        'recent_month': format_jalali(today - timedelta(days=28), persian_digits=False),
        'yesterday': format_jalali(today - timedelta(days=1), persian_digits=False),
    }
    try:
        start, end = date_boundary(start_label[:32]), date_boundary(end_label[:32])
        if start > end or end.date() > today or (end - start).days >= MAX_RANGE_DAYS:
            raise ValueError
    except (ValueError, OverflowError):
        context['error'] = 'تاریخ‌ها را به شمسی وارد کنید. بازه باید حداکثر یک سال و تا امروز باشد.'
        return render(request, 'core/website_article_report.html', context, status=400)

    rows, (other_requests, other_booked) = report_rows(start, end + timedelta(days=1))
    total_requests = sum(row['requests'] for row in rows)
    total_booked = sum(row['booked'] for row in rows)
    context.update(
        rows=rows,
        total_requests=total_requests,
        total_booked=total_booked,
        total_rate=round(total_booked * 100 / total_requests, 1) if total_requests else None,
        other_requests=other_requests,
        other_booked=other_booked,
    )
    return render(request, 'core/website_article_report.html', context)
