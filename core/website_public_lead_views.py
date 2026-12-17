"""Public consultation form for visitors arriving from GreenLife's website."""
from urllib.parse import urlparse

from django import forms
from django.db import transaction
from django.shortcuts import render

from .agent_acquisition import EVENT_SOURCE, landing, public_url
from .instagram_views import InstagramLeadForm
from .lead_ingest_views import _assign_lead, _source_profile
from .models import DuplicateLeadError, LEAD_DUPLICATE_MESSAGE, ReferralLead


class WebsiteLeadForm(InstagramLeadForm):
    interested_service = forms.CharField(
        label='توضیحات', max_length=160, required=False,
        widget=forms.Textarea(attrs={'rows': 3, 'placeholder': 'اختیاری'}),
    )
    consent = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Match the server's minimum digit count for local and international input.
        self.fields['phone'].widget.attrs.update({
            'placeholder': '09xxxxxxxxx',
            'inputmode': 'tel', 'autocomplete': 'tel', 'dir': 'ltr',
            'pattern': r'(?:\P{Nd}*\p{Nd}){10,}\P{Nd}*',
            'title': 'شماره موبایل باید دست‌کم ۱۰ رقم داشته باشد.',
        })
        self.fields['phone'].widget.input_type = 'tel'
        self.fields['full_name'].widget.attrs['placeholder'] = 'نام شما'


def _website_page(raw):
    """Accept attribution only from GreenLife's own public website."""
    value = str(raw or '').strip()[:500]
    try:
        parsed = urlparse(value)
    except ValueError:
        return ''
    if parsed.scheme not in ('http', 'https') or (parsed.hostname or '').lower() not in (
        'greenlifeclinics.com', 'www.greenlifeclinics.com',
    ):
        return ''
    return value


def website_lead(request):
    source_page = _website_page(request.GET.get('page'))
    if source_page == EVENT_SOURCE:
        return landing(request, 'event')
    cta_label = str(request.GET.get('cta') or '').strip()[:120]
    form = WebsiteLeadForm(request.POST or None)
    completed = False

    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        try:
            with transaction.atomic():
                lead = ReferralLead.objects.create(
                    referrer=_source_profile('website'),
                    full_name=data['full_name'].strip(),
                    phone=data['phone'],
                    interested_service=(data.get('interested_service') or '').strip(),
                    status='new',
                    source='link',
                    source_url=source_page,
                    notes='ورودی فرم مشاوره وب‌سایت' + (
                        ' | صفحه: ' + source_page if source_page else ''
                    ) + (' | دکمه: ' + cta_label if cta_label else ''),
                )
                _assign_lead(lead, 'website')
        except DuplicateLeadError:
            form.add_error('phone', LEAD_DUPLICATE_MESSAGE)
        else:
            completed = True
            form = WebsiteLeadForm()

    return render(request, 'core/website_lead.html', {
        'form': form,
        'completed': completed,
        'website_form': True,
        'friend_url': public_url('friend'),
        # Offer help to undecided organic visitors only. Paid/coded campaigns
        # must retain their original attribution and existing form.
        'offer_topics': request.method == 'GET' and not urlparse(source_page).query
                        and not any(k.startswith('utm_') for k in request.GET),
    })
