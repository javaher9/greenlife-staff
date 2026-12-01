"""Public, multilingual consultation intake shared by YouTube and the Telegram bot."""
import re
from urllib.parse import urlencode

from django import forms
from django.db import transaction
from django.shortcuts import render
from django.urls import reverse
from django.utils.cache import patch_vary_headers
from django.utils.translation.trans_real import parse_accept_lang_header
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .instagram_views import _social_source_profile
from .lead_routing import assign_social_lead
from .models import Country, DuplicateLeadError, ReferralLead

LANGUAGES = {'en': 'English', 'tr': 'Türkçe', 'fa': 'فارسی'}
COPY = {
    'en': dict(title='Request a consultation', intro='Choose your clinic and the language you’d like us to call you in.',
               name='Your name', phone='Phone number with country code', clinic='Preferred clinic',
               language='Call language', choose='Choose a clinic', submit='Request a call',
               consent='I agree to a call from Green Life Clinics about my request.',
               done='Thank you for your request', received='Our team will follow up using the number you provided.',
               required='Please complete this field.', invalid='Please check your selection.',
               phone_error='Enter your number with its country code, for example +90 5XX XXX XX XX.',
               cities=('Istanbul', 'Tehran · Niavaran', 'Tehran · Pounak', 'Isfahan')),
    'tr': dict(title='Danışmanlık talebi', intro='Kliniğinizi ve sizi hangi dilde aramamızı istediğinizi seçin.',
               name='Adınız ve soyadınız', phone='Ülke koduyla telefon numaranız', clinic='Tercih ettiğiniz klinik',
               language='Görüşme dili', choose='Klinik seçin', submit='Beni arayın',
               consent='Talebimle ilgili olarak Green Life Clinics tarafından aranmayı kabul ediyorum.',
               done='Talebiniz için teşekkürler', received='Ekibimiz verdiğiniz numaradan sizinle iletişime geçecek.',
               required='Lütfen bu alanı doldurun.', invalid='Lütfen seçiminizi kontrol edin.',
               phone_error='Numaranızı ülke koduyla girin. Örnek: +90 5XX XXX XX XX.',
               cities=('İstanbul', 'Tahran · Niyavaran', 'Tahran · Punak', 'İsfahan')),
    'fa': dict(title='درخواست مشاوره', intro='شعبه و زبانی را که دوست دارید با شما تماس بگیریم انتخاب کنید.',
               name='نام و نام خانوادگی', phone='شماره تماس با کد کشور', clinic='شعبه دلخواه',
               language='زبان تماس', choose='انتخاب شعبه', submit='با من تماس بگیرید',
               consent='موافقم گرین‌لایف برای پیگیری این درخواست با من تماس بگیرد.',
               done='ممنون از درخواست شما', received='تیم گرین‌لایف با شماره‌ای که وارد کردید پیگیری می‌کند.',
               required='لطفاً این قسمت را تکمیل کنید.', invalid='لطفاً انتخاب خود را بررسی کنید.',
               phone_error='شماره را با کد کشور وارد کنید؛ برای نمونه ‎+98 912 XXX XXXX.',
               cities=('استانبول', 'تهران · نیاوران', 'تهران · پونک', 'اصفهان')),
}
MARKETS = {'istanbul': 'TR', 'niavaran': 'IR', 'pounak': 'IR', 'isfahan': 'IR'}
SOURCES = {'youtube': 'یوتیوب', 'telegram': 'تلگرام'}
VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')
DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


def page_language(request):
    lang = request.GET.get('lang', '')
    if lang in LANGUAGES:
        return lang
    for tag, quality in parse_accept_lang_header(request.headers.get('Accept-Language', '')):
        candidate = tag.split('-')[0]
        if quality > 0 and candidate in LANGUAGES:
            return candidate
    return 'en'


class ConsultationForm(forms.Form):
    full_name = forms.CharField(max_length=140, widget=forms.TextInput(attrs={'autocomplete': 'name'}))
    phone = forms.CharField(max_length=30, widget=forms.TextInput(attrs={
        'type': 'tel', 'dir': 'ltr', 'inputmode': 'tel', 'autocomplete': 'tel', 'placeholder': '+90 …'}))
    clinic = forms.ChoiceField()
    preferred_language = forms.ChoiceField(choices=LANGUAGES.items())
    consent = forms.BooleanField()

    def __init__(self, *args, lang, countries, **kwargs):
        super().__init__(*args, **kwargs)
        words = COPY[lang]
        self.words = words
        self.fields['clinic'].choices = [('', words['choose'])] + [
            (slug, label) for (slug, code), label in zip(MARKETS.items(), words['cities']) if code in countries]
        for field in self.fields.values():
            field.error_messages.update(required=words['required'], invalid_choice=words['invalid'],
                                        max_length=words['invalid'])

    def clean_phone(self):
        raw = self.cleaned_data['phone'].translate(DIGITS)
        value = re.sub(r'[\s().-]', '', raw)
        if value.startswith('00'):
            value = '+' + value[2:]
        if re.fullmatch(r'09[0-9]{9}', value):
            return value
        if not re.fullmatch(r'\+[1-9][0-9]{7,14}', value):
            raise forms.ValidationError(self.words['phone_error'])
        return value


@never_cache
@require_http_methods(['GET', 'POST'])
def consultation(request, source):
    lang = page_language(request)
    words = COPY[lang]
    video = request.GET.get('v', '') if source == 'youtube' else ''
    video = video if VIDEO_ID.fullmatch(video) else ''
    countries = Country.objects.filter(is_active=True, code__in=MARKETS.values()).in_bulk(field_name='code')
    clinic_hint = request.GET.get('clinic', '')
    if MARKETS.get(clinic_hint) not in countries:
        clinic_hint = ''
    form = ConsultationForm(request.POST if request.method == 'POST' else None, lang=lang,
                            countries=countries, initial={'preferred_language': lang, 'clinic': clinic_hint})
    completed = False
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        clinic = data['clinic']
        city = dict(zip(MARKETS, COPY['fa']['cities']))[clinic]
        source_url = 'https://t.me/Greenlifeclinicsbot'
        if source == 'youtube':
            source_url = 'https://www.youtube.com/watch?v=' + video if video else 'https://www.youtube.com/@greenlifeclinic'
        notes = (f"[channel:{source}] | منبع: {SOURCES[source]} | شعبه: {city} | "
                 f"زبان تماس: {LANGUAGES[data['preferred_language']]} | رضایت تماس ثبت شد")
        if video:
            notes += f' | [youtube_video:{video}]'
        try:
            with transaction.atomic():
                lead = ReferralLead.objects.create(
                    referrer=_social_source_profile(source), full_name=data['full_name'], phone=data['phone'],
                    preferred_language=data['preferred_language'], country=countries[MARKETS[clinic]],
                    source='link', source_url=source_url, notes=notes, status='new')
                assign_social_lead(lead, group_name='وب سایت', notification_title=f'لید جدید {SOURCES[source]}')
        except DuplicateLeadError:
            pass  # The existing request is already in Staff. Keep the public response identical.
        completed = True
    route = reverse(source + '_consultation')
    choices = [(code, label, route + '?' + urlencode(dict(lang=code, **({'v': video} if video else {}), **({'clinic': clinic_hint} if clinic_hint else {}))))
               for code, label in LANGUAGES.items()]
    response = render(request, 'core/social_consultation.html', {
        'words': words, 'lang': lang, 'direction': 'rtl' if lang == 'fa' else 'ltr',
        'choices': choices, 'form': form, 'completed': completed})
    patch_vary_headers(response, ('Accept-Language',))
    return response
