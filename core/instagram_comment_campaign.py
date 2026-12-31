"""First-party, consent-based conversion tracking for the DEFINE pilot.

No Instagram identities or contact information are returned by this snapshot.
A comment is not a lead; a submitted, deduplicated callback form is.
"""
from django.db.models import Count, Q
from django.urls import reverse

PILOT_SLUG = 'define-comment'
PILOT_PAGE = 'greenlifeclinics'
PILOT_HANDLE = '@greenlifeclinics'
PILOT_KEY = '[instagram_campaign:define-comment]'
PILOT_POST = 'https://www.instagram.com/reel/DgkhrBPuCM2/'
PILOT_QUERY = '?source=greenlifeclinics&campaign=define-comment'


def is_define_pilot(request, *, advertising):
    return (not advertising and request.GET.get('source') == PILOT_PAGE
            and request.GET.get('campaign') == PILOT_SLUG)


def pilot_form_url():
    return reverse('instagram_lead') + PILOT_QUERY


def conversion_snapshot(leads):
    # Use the canonical URL instead of mutable follow-up notes. Count unique
    # lead rows, not appointments, and exclude other pages and campaigns.
    scoped = leads.filter(
        referrer__user__username='instagram-lead-source',
        source='link',
        source_url__endswith=pilot_form_url(),
    )
    stats = scoped.aggregate(
        total=Count('pk', distinct=True),
        assigned=Count('pk', filter=Q(assigned_to__isnull=False), distinct=True),
        booked=Count('pk', filter=Q(appointments__status__in=('booked', 'arrived', 'completed', 'no_show', 'cancelled')), distinct=True),
        visited=Count('pk', filter=Q(appointments__status__in=('arrived', 'completed')), distinct=True),
        won=Count('pk', filter=Q(status='won'), distinct=True),
    )
    return {
        'title': 'پایلوت تبدیل کامنت دیفاین',
        'form_url': pilot_form_url(),
        'post_url': PILOT_POST,
        'stats': {
            'لید ثبت‌شده': stats['total'],
            'ارجاع به کال‌سنتر': stats['assigned'],
            'لید دارای نوبت ثبت‌شده': stats['booked'],
            'لید دارای مراجعه': stats['visited'],
            'لید با وضعیت فروش موفق': stats['won'],
        },
        'notes': 'آمار از فرم اختصاصی و رکوردهای Staff است؛ پیام ارسالی و مبلغ درآمد هنوز تأیید نشده‌اند. لینک فقط پس از تست استقرار ارسال شود.',
        'callback_message': 'سلام، ممنون از علاقه‌تان به دیفاین. برای بررسی تناسب این روش با شرایط شما، اگر مایل به تماس کارشناسان گرین‌لایف هستید، لطفاً فرم درخواست تماس را تکمیل کنید. انتخاب درمان بعد از ارزیابی تخصصی انجام می‌شود.',
    }
