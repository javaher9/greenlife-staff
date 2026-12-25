import re
from datetime import timedelta

from django import forms
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from .forms import normalize_phone
from .models import Activity, Advertisement, Application, Candidate

CHANNELS = ('website', 'divar', 'instagram', 'linkedin', 'jobinja', 'jobvision',
            'irantalent', 'telegram')


class Intake(forms.Form):
    name = forms.CharField(label='نام و نام خانوادگی', max_length=160)
    phone = forms.CharField(label='موبایل', max_length=40, widget=forms.TextInput(
        attrs={'inputmode': 'tel', 'dir': 'ltr'}))
    city = forms.CharField(label='شهر', max_length=120)
    experience = forms.CharField(label='خلاصه سوابق و مهارت‌های مرتبط', max_length=3000,
                                 widget=forms.Textarea(attrs={'rows': 5}))
    start = forms.CharField(label='زمان شروع و نوع همکاری دلخواه', max_length=150)
    salary = forms.IntegerField(label='حقوق ماهانه پیشنهادی به تومان (اختیاری)',
                                min_value=0, max_value=10**12, required=False)
    consent = forms.BooleanField(label='با ذخیره اطلاعات برای بررسی درخواست و تماس استخدامی موافقم.')


def publications():
    return Advertisement.objects.filter(
        status='active', source='website', external_id='public-careers',
        job__status='open', job__country__code='IR', job__owner__is_active=True,
    ).filter(Q(expires_at=None) | Q(expires_at__gte=timezone.localdate()))


@never_cache
@csrf_protect
@require_http_methods(['GET', 'POST'])
def careers(request, pk=None):
    source = request.GET.get('utm_source', 'website').lower()
    if source not in CHANNELS:
        source = 'website'
    actor = get_user_model().objects.filter(username='careers-intake', is_active=False,
                                            is_staff=False, is_superuser=False).first()
    ads = publications() if actor else Advertisement.objects.none()
    context = {'source': source}
    page = 'recruitment/careers.html'
    if pk is None:
        return render(request, page, dict(context, ads=ads.values('pk', 'title', 'body')))
    ad = get_object_or_404(ads, pk=pk)
    form = Intake(request.POST if request.method == 'POST' else None)
    if form.is_valid():
        try:
            phone = normalize_phone(form.cleaned_data['phone'], 'IR')
            if not re.fullmatch(r'\+989[0-9]{9}', phone):
                raise forms.ValidationError('شماره موبایل ایران را وارد کنید.')
        except forms.ValidationError as exc:
            form.add_error('phone', exc)
        else:
            key = salted_hmac('careers', request.META.get('REMOTE_ADDR', '')).hexdigest()
            cache.add(key, 0, 600)
            if cache.incr(key) > 30:
                return HttpResponse('کمی بعد دوباره تلاش کنید.', status=429)
            save_application(pk, actor, source, phone, form.cleaned_data)
            return render(request, page, {'done': True})
    return render(request, page, dict(context, ad=ad, form=form))


@transaction.atomic
def save_application(pk, actor, source, phone, data):
    ad = get_object_or_404(publications().select_related('job').select_for_update(), pk=pk)
    job = ad.job
    candidate, created = Candidate.objects.get_or_create(
        country_id=job.country_id, phone=phone,
        defaults=dict(name=data['name'], city=data['city'], resume_text=data['experience']))
    if not created and ' '.join(candidate.name.split()) != ' '.join(data['name'].split()):
        Activity.objects.create(job=job, actor=actor, kind='intake_review',
                                text=f"بررسی دستی مغایرت نام و شماره تأییدنشده {phone} در فرم عمومی")
        return
    app, new = Application.objects.get_or_create(
        candidate=candidate, job=job,
        defaults=dict(owner=job.owner, created_by=actor, requested_salary=data['salary'],
                      source=source if source in CHANNELS[:4] else 'other',
                      source_detail=f'{source} / ad-{pk}', next_action='تأیید شماره و بررسی سوابق',
                      next_action_at=timezone.now() + timedelta(days=1)))
    if new:
        Activity.objects.create(
            job=job, actor=actor, application=app, kind='note',
            text=f"فرم عمومی با رضایت تماس، شماره تأیید نشده | {source}\n"
                 f"{data['city']} | {data['start']}\n{data['experience']}")


def channel_report(applications):
    """Aggregate public intake only, preserving the caller's country scope."""
    from django.db.models import Case, CharField, Count, Value, When
    labels = ('سایت', 'دیوار', 'اینستاگرام', 'لینکدین', 'جابینجا',
              'جاب‌ویژن', 'ایران‌تلنت', 'تلگرام')
    channel = Case(*[
        When(source_detail__startswith=key + ' / ad-', then=Value(key))
        for key in CHANNELS
    ], output_field=CharField())
    groups = applications.filter(created_by__username='careers-intake').order_by().values(
        channel=channel).annotate(
            total=Count('pk'),
            pending=Count('pk', filter=Q(stage='new')),
            hired=Count('pk', filter=Q(stage='hired')))
    by_channel = {group['channel']: group for group in groups}
    return [dict(key=key, label=label, stats=by_channel.get(key))
            for key, label in zip(CHANNELS, labels)]
