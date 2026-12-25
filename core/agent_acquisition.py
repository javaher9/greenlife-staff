"""Public opt-in agents and acquisition results. A view/click is never a lead."""
from decimal import Decimal

from django import forms
from django.conf import settings
from django.core.cache import cache
from django.db.models import Exists, OuterRef
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .agent_campaigns import TAG
from .agent_intake import capture, valid_phone
from .agent_revenue import revenue_by_lead
from .call_center_identity import call_center_display_name
from .call_plaque_models import LeadCallSession
from .models import LeadFollowUpLog, VisitAppointment

EVENT_SOURCE = TAG + 'event-20261218'
# Keep the already-distributed event QR valid. Only agent forms are credited.
AGENTS = {
    'price': ('راهنمای هزینه', 'پرسش دربارهٔ هزینهٔ خدمات', 'هزینهٔ کدام بخش را می‌خواهید؟',
              ('مشاورهٔ اولیه', 'جلسات دستگاه', 'کل دوره')),
    'branch': ('راهنمای شعب', 'انتخاب شعبه و زمان مراجعه', 'کدام شعبه به شما نزدیک‌تر است؟',
               ('نیاوران', 'پونک', 'اصفهان', 'هنوز نمی‌دانم')),
    'guide': ('راهنمای شروع', 'درخواست راهنمایی از خوانندگان سایت', 'از کجا شروع کنیم؟',
              ('روند مشاوره', 'معرفی خدمات', 'مدت جلسات')),
    'friend': ('معرفی دوستان', 'ورود از لینک معرفی پس از ثبت درخواست', 'خوش آمدید',
               ('آشنایی با خدمات', 'هزینه‌ها', 'هماهنگی مراجعه')),
    'hypnosis': ('هیپنوتیزم حضوری', 'درخواست هماهنگی جلسه حضوری', 'درخواست جلسه حضوری هیپنوتیزم',
                 ('نیاوران', 'پونک', 'اصفهان', 'برای انتخاب شعبه راهنمایی می‌خواهم')),
    'event': ('رویداد ۲۷ آذر', 'درخواست تماس از کد رویداد', 'بعد از رویداد با شما تماس بگیریم؟',
              ('گفت‌وگو با کارشناس', 'هزینه‌ها', 'هماهنگی مراجعه')),
}


def public_url(key):
    return settings.PUBLIC_BASE_URL + reverse('agent_landing', args=[key])


class CallbackForm(forms.Form):
    full_name = forms.CharField(label='نام شما', max_length=140, widget=forms.TextInput(
        attrs={'autocomplete': 'name', 'placeholder': 'نام و نام خانوادگی'}))
    phone = forms.CharField(label='شماره موبایل', max_length=30, widget=forms.TextInput(
        attrs={'type':'tel', 'dir':'ltr', 'inputmode':'tel', 'autocomplete':'tel', 'placeholder':'09xxxxxxxxx'}))
    topic = forms.ChoiceField(required=False, widget=forms.RadioSelect)
    interested_service = forms.CharField(max_length=100, required=False, widget=forms.Textarea(
        attrs={'rows':2, 'placeholder':'مثلاً ساعت مناسب برای تماس'}))

    def __init__(self, key, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['topic'].choices = [(str(i), option) for i, option in enumerate(AGENTS[key][3])]
        if key == 'hypnosis':
            self.fields.pop('interested_service')
            self.fields['contact_consent'] = forms.BooleanField(required=True, label='موافقم گرین‌لایف فقط برای هماهنگی همین درخواست با من تماس بگیرد.')

    def clean_phone(self):
        value = valid_phone(self.cleaned_data['phone'])
        if not value:
            raise forms.ValidationError('لطفاً شماره موبایل معتبر وارد کنید.')
        return value


@never_cache
@require_http_methods(['GET', 'POST'])
def landing(request, key):
    if key not in AGENTS:
        raise Http404
    label, _, title, topics = AGENTS[key]
    form = CallbackForm(key, request.POST if request.method == 'POST' else None)
    if request.method == 'GET' and request.GET.get('topic') in {str(i) for i in range(len(topics))}:
        form.initial['topic'] = request.GET['topic']
    completed = False
    if request.method == 'POST' and form.is_valid():
        # Bound submissions before doing a historical phone check. Don't
        # collect a visitor profile or expose the existence of old records.
        peer = request.META.get('HTTP_X_REAL_IP') or request.META.get('REMOTE_ADDR','')
        bucket = 'gl-callback:' + salted_hmac('gl-inbound', peer).hexdigest()
        cache.add(bucket, 0, timeout=60)
        try:
            attempts = cache.incr(bucket)
        except ValueError:  # expiration between add and increment
            attempts = 1
        if attempts > 25:
            form.add_error(None, 'لطفاً یک دقیقه دیگر دوباره تلاش کنید.')
        elif not request.POST.get('company_url'):
            data = form.cleaned_data
            topic = topics[int(data['topic'])] if data['topic'] else ''
            data['interested_service'] = ' · '.join(filter(None, (label, topic, data.get('interested_service', ''))))
            capture(data, key, label, source_url=EVENT_SOURCE if key == 'event' else '')
            completed = True
        else:
            completed = True
    return render(request, 'core/website_lead.html', {
        'form': form, 'website_form': True, 'completed': completed,
        'agent_key': key, 'agent_title': title, 'friend_url': None if key == 'hypnosis' else public_url('friend'),
    })


def _counters(finance):
    row = dict(fresh=0, returning=0, delivered=0, pending=0, contacted=0, booked=0)
    if finance:
        row.update(sold=0, salesMillions=Decimal(0), receivedMillions=Decimal(0), depositMillions=Decimal(0))
    return row


def acquisition(leads, start, now, finance):
    """Same visibility as the room. One immutable acquisition key per lead."""
    cohort = leads.filter(created_at__gte=start, created_at__lt=now, agent_intake__agent__in=AGENTS).order_by()
    receipts = revenue_by_lead(cohort.filter(agent_intake__fresh=True), now) if finance else {}
    window = dict(lead_id=OuterRef('pk'), created_at__gte=OuterRef('created_at'), created_at__lt=now)
    rows = cohort.select_related('agent_intake','assigned_to__user').only(
        'agent_intake__agent','agent_intake__fresh','assigned_to__user__username',
        'assigned_to__user__first_name','assigned_to__user__last_name',
    ).annotate(
        tried=Exists(LeadFollowUpLog.objects.filter(action='attempt', **window)) |
              Exists(LeadCallSession.objects.filter(state='final', **window)),
        has_visit=Exists(VisitAppointment.objects.filter(**window).exclude(status__in=('cancelled','no_show'))),
    )
    totals = _counters(finance)
    agents = {k:dict(key=k, label=cfg[0], description=cfg[1], url=public_url(k), flowers={},
                     **_counters(finance)) for k, cfg in AGENTS.items()}
    for lead in rows.iterator(chunk_size=500):
        agent = agents[lead.agent_intake.agent]
        if not lead.agent_intake.fresh:
            totals['returning'] += 1
            agent['returning'] += 1
            continue
        targets = [totals, agent]
        if lead.assigned_to_id:
            flower = agent['flowers'].setdefault(lead.assigned_to_id, dict(
                name=call_center_display_name(lead.assigned_to), **_counters(finance)))
            targets.append(flower)
        for group in targets:
            group['fresh'] += 1
            group['delivered' if lead.assigned_to_id else 'pending'] += 1
            group['contacted'] += int(lead.tried)
            group['booked'] += int(lead.has_visit)
            for field, value in receipts.get(lead.pk, {}).items():
                group[field] += value
    for agent in agents.values():
        agent['flowers'] = sorted(agent['flowers'].values(), key=lambda f:(-f['fresh'], f['name']))
    return dict(finance=finance, stamp=now.strftime('%H:%M:%S'), totals=totals, agents=list(agents.values()))
