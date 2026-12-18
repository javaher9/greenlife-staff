from .lead_contacts import create_with_contacts
from .lead_phone_forms import LeadPhonesCreateMixin
from .lead_group_names import operational_group_name
from .instagram_ad_attribution import normalize_ad_page
from .instagram_comment_campaign import is_define_pilot, pilot_form_url, PILOT_KEY
from django import forms
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from .models import Attendance, CallCenterLeadGroup, DuplicateLeadError, EmployeeProfile, LEAD_DUPLICATE_MESSAGE, ReferralLead, ReferralProfile, StaffNotification, normalize_lead_phone


INSTAGRAM_GROUP_NAME = 'اینستاگرام - لینک'
INSTAGRAM_MANUAL_GROUP_NAME = 'اینستاگرام - دستی'
TELEGRAM_GROUP_NAME = 'تلگرام - لینک'

INSTAGRAM_PAGE_SOURCES = {
    'greenlifeclinics': 'Greenlifeclinics',
    'drjavaherian': 'Drjavaherian',
    'greenlife_before_after': 'Greenlife.before.after',
    'greenlife_cafe': 'Greenlife.cafe',
    'greenlife_rejim_ir': 'Greenlife.rejim.ir',
    'greenlife_camp': 'Greenlife.camp',
}
INSTAGRAM_DEFAULT_PAGE = 'greenlifeclinics'


class InstagramLeadForm(forms.Form):
    full_name = forms.CharField(
        label='نام و نام خانوادگی',
        max_length=140,
        widget=forms.TextInput(attrs={
            'placeholder': 'نام و نام خانوادگی',
            'autocomplete': 'name',
        }),
    )
    phone = forms.CharField(
        label='شماره موبایل',
        max_length=30,
        widget=forms.TextInput(attrs={
            'placeholder': 'مثلاً 09121234567',
            'inputmode': 'tel',
            'autocomplete': 'tel',
            'dir': 'ltr',
        }),
    )
    interested_service = forms.CharField(
        label='خدمت موردنظر',
        max_length=160,
        required=False,
        widget=forms.TextInput(attrs={'placeholder': 'اختیاری؛ مثلاً لاغری موضعی'}),
    )
    consent = forms.BooleanField(
        label='اجازه می‌دهم کارشناسان گرین‌لایف برای راهنمایی با من تماس بگیرند.'
    )

    def clean_phone(self):
        value = normalize_lead_phone(self.cleaned_data['phone'])
        digits=''.join(ch for ch in value if ch.isdigit())
        if len(digits) < 10:
            raise forms.ValidationError('شماره موبایل معتبر وارد کنید.')
        if ReferralLead.recent_duplicate_for_phone(value):
            raise forms.ValidationError(LEAD_DUPLICATE_MESSAGE)
        return value


class InstagramAdsLeadForm(InstagramLeadForm):
    """Paid Instagram ads: minimal three-field form with no consent checkbox."""
    interested_service = forms.CharField(
        label='توضیحات', max_length=160, required=False,
        widget=forms.Textarea(attrs={
            'rows': 3,
            'placeholder': 'مثلاً: شکم و پهلو چربی بیشتری دارد؛ قدم ۱۶۵ و وزنم ۸۰ کیلو است؛ درباره تعداد جلسات سؤال دارم.',
        }),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields.pop('consent', None)
        # The labels already identify each field; keep input hints unobtrusive.
        self.fields['full_name'].widget.attrs['placeholder'] = ''
        self.fields['phone'].widget.attrs['placeholder'] = '09xxxxxxxxx'


class InstagramManualLeadForm(LeadPhonesCreateMixin,InstagramLeadForm):
    # Required for every staff user, including admins/superusers. Keeping this
    # validation in the form prevents bypassing the requirement by posting
    # directly to the endpoint.
    interested_service = forms.CharField(
        label='توضیحات',
        max_length=160,
        required=True,
        error_messages={'required': 'وارد کردن توضیحات برای ثبت لید الزامی است.'},
        widget=forms.Textarea(attrs={
            'rows': 3,
            'placeholder': 'توضیحی راجع به قد، وزن، محل سکونت، اندام چاق یا سابقه دنبال کردن ما بدهید',
        }),
    )
    instagram_page = forms.ChoiceField(
        label='پیج مبدا',
        choices=tuple(INSTAGRAM_PAGE_SOURCES.items()),
        initial=INSTAGRAM_DEFAULT_PAGE,
    )


def _instagram_page_source(raw):
    slug = str(raw or '').strip().lower()
    if slug not in INSTAGRAM_PAGE_SOURCES:
        slug = INSTAGRAM_DEFAULT_PAGE
    return slug, INSTAGRAM_PAGE_SOURCES[slug]


def _instagram_source_profile():
    user, _ = User.objects.get_or_create(
        username='instagram-lead-source',
        defaults={
            'first_name': 'اینستاگرام',
            'last_name': 'گرین‌لایف',
            'is_active': False,
        },
    )
    if user.has_usable_password():
        user.set_unusable_password()
        user.save(update_fields=['password'])
    profile, _ = ReferralProfile.objects.get_or_create(
        user=user,
        defaults={
            'referral_code': 'GLINSTAGRAM',
            'is_active': False,
            'created_by': None,
        },
    )
    return profile


def _social_source_profile(channel):
    label = {'telegram': 'تلگرام', 'youtube': 'یوتیوب'}[channel]
    user, _ = User.objects.get_or_create(
        username=f'{channel}-lead-source',
        defaults={
            'first_name': label,
            'last_name': 'گرین‌لایف',
            'is_active': False,
        },
    )
    if user.has_usable_password():
        user.set_unusable_password()
        user.save(update_fields=['password'])
    profile, _ = ReferralProfile.objects.get_or_create(
        user=user,
        defaults={
            'referral_code': 'GL' + channel.upper(),
            'is_active': False,
            'created_by': None,
        },
    )
    return profile


def _assign_instagram_lead(lead, group_name=INSTAGRAM_GROUP_NAME, notification_title='لید جدید اینستاگرام'):
    candidates = EmployeeProfile.objects.filter(role='call_center', is_active=True, user__is_active=True)
    today = timezone.localdate()
    # A remote operator on a declared break is unavailable for new DM leads;
    # existing lead ownership is never moved or reassigned.
    paused_users=Attendance.objects.filter(
        date=today, break_started_at__isnull=False, check_out__isnull=True,
    ).values_list('user_id',flat=True)
    candidates=candidates.exclude(user_id__in=paused_users)

    # Friday routing is presence-driven: once a call-center operator checks in,
    # new Instagram/Telegram/manual leads go only to the operators currently at
    # the center. Clocking out removes that operator from the live Friday pool.
    if today.weekday() == 4:
        active_user_ids = Attendance.objects.filter(
            date=today,
            check_in__isnull=False,
            check_out__isnull=True,
            user__profile__role='call_center',
            user__profile__is_active=True,
            user__is_active=True,
        ).values_list('user_id', flat=True)
        candidates = candidates.filter(user_id__in=active_user_ids)

    operator = (
        candidates
        .annotate(open_leads=Count(
            'assigned_referral_leads',
            filter=Q(assigned_referral_leads__status__in=('new', 'contacted', 'appointment')),
        ))
        .order_by('open_leads', 'id')
        .first()
    )
    if not operator:
        return None

    group, _ = CallCenterLeadGroup.objects.get_or_create(
        name=operational_group_name(group_name),
        defaults={'owner': None, 'is_default': False},
    )
    lead.assigned_to = operator
    lead.group = group
    lead.save(update_fields=['assigned_to', 'group', 'updated_at'])
    StaffNotification.objects.create(
        user=operator.user,
        title=notification_title,
        message=f'{lead.full_name} با شماره {lead.phone} به گروه «{group_name}» اضافه شد.',
        notification_type='call_center_lead',
        related_date=timezone.localdate(),
    )
    return operator


def instagram_lead(request):
    """Organic links keep their own page source while reusing the approved design."""
    return _public_instagram_lead(request, advertising=False)


def instagram_ads_lead(request):
    """Single public ad URL, optionally tagged with the external publisher."""
    return _public_instagram_lead(request, advertising=True)


@login_required
def instagram_ads_link_builder(request):
    """Staff-only generator for an ad link identifying its publisher page."""
    return render(request, 'core/instagram_ads_link_builder.html', {
        'ads_base_url': request.build_absolute_uri(reverse('instagram_ads_lead')),
    })


def _public_instagram_lead(request, *, advertising):
    page_slug, page_label = _instagram_page_source(request.GET.get('source'))
    advertiser_page = normalize_ad_page(request.GET.get('ad_page')) if advertising else ''
    # The pilot alone requires explicit consent. Preserve existing ad/organic forms.
    pilot = is_define_pilot(request, advertising=advertising)
    form_class = InstagramLeadForm if pilot else InstagramAdsLeadForm
    form = form_class(request.POST if request.method == 'POST' else None,
                      initial={'interested_service': 'مشاوره دیفاین'} if pilot else None)
    completed = False
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        if advertising:
            notes = 'ورودی تبلیغات اینستاگرام | منبع: تبلیغات | [entry:advertising]'
            if advertiser_page:
                notes += f' | پیج تبلیغ‌کننده: {advertiser_page} | [ad_page:{advertiser_page}]'
        else:
            notes = (
                f'ورودی مستقیم فرم اینستاگرام | پیج: {page_label} | '
                f'[instagram_page:{page_slug}]'
            )
            if pilot:
                notes += ' | ' + PILOT_KEY
        try:
            lead = ReferralLead.objects.create(
                referrer=_instagram_source_profile(),
                full_name=data['full_name'].strip(),
                phone=data['phone'],
                interested_service=(data.get('interested_service') or ('مشاوره دیفاین' if pilot else '')).strip(),
                status='new',
                source='link',
                source_url=request.build_absolute_uri(pilot_form_url() if pilot else None)[:500],
                notes=notes,
            )
        except DuplicateLeadError:
            form.add_error('phone', LEAD_DUPLICATE_MESSAGE)
        else:
            if advertising:
                _assign_instagram_lead(lead, group_name=INSTAGRAM_GROUP_NAME, notification_title='لید جدید تبلیغات')
            else:
                _assign_instagram_lead(lead)
            completed = True
            form = form_class()

    return render(request, 'core/instagram_lead.html', {
        'form': form,
        'completed': completed,
        'instagram_page': page_label,
        'advertising': not pilot,  # keep all pre-existing form visuals unchanged
        'define_pilot': pilot,
    })


def telegram_lead(request):
    form = InstagramLeadForm(request.POST or None)
    completed = False
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        try:
            lead = ReferralLead.objects.create(
                referrer=_social_source_profile('telegram'),
                full_name=data['full_name'].strip(),
                phone=data['phone'],
                interested_service=(data.get('interested_service') or '').strip(),
                status='new',
                source='link',
                source_url=request.build_absolute_uri()[:500],
                notes='ورودی مستقیم فرم تلگرام Green Life',
            )
        except DuplicateLeadError:
            form.add_error('phone', LEAD_DUPLICATE_MESSAGE)
        else:
            _assign_instagram_lead(
                lead,
                group_name=TELEGRAM_GROUP_NAME,
                notification_title='لید جدید تلگرام',
            )
            completed = True
            form = InstagramLeadForm()

    return render(request, 'core/instagram_lead.html', {
        'form': form,
        'completed': completed,
    })


@login_required(login_url='/login/')
def instagram_manual_lead(request):
    profile=getattr(request.user,'profile',None)
    if not (request.user.is_superuser or (profile and profile.is_active and (profile.role in ('admin','call_center','quality_control') or profile.can_register_instagram_dm_lead))):
        return redirect('dashboard')
    post_data = None
    if request.method == 'POST':
        post_data = request.POST.copy()
        # The customer has already supplied their phone number in Instagram DM;
        # keep the public consent field out of the internal staff workflow.
        post_data['consent'] = 'on'
        # Backward-compatible default for staff who submit an older cached form.
        if not post_data.get('instagram_page'):
            post_data['instagram_page'] = INSTAGRAM_DEFAULT_PAGE

    form = InstagramManualLeadForm(post_data, initial={'instagram_page': INSTAGRAM_DEFAULT_PAGE})
    completed = False
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        page_slug, page_label = _instagram_page_source(data.get('instagram_page'))
        staff_name = request.user.get_full_name() or request.user.username
        try:
            lead = ReferralLead(
                referrer=_instagram_source_profile(),
                full_name=data['full_name'].strip(),
                phone=data['phone'],
                interested_service=(data.get('interested_service') or '').strip(),
                status='new',
                source='panel',
                source_url=request.build_absolute_uri()[:500],
                notes=f'اینستاگرام - دستی | پیج: {page_label} | [instagram_page:{page_slug}] | ثبت از دایرکت توسط {staff_name}',
                created_by=request.user,
            )
            create_with_contacts(lead,data.get('additional_phones',[]))
        except DuplicateLeadError:
            form.add_error('phone', LEAD_DUPLICATE_MESSAGE)
        else:
            _assign_instagram_lead(
                lead,
                group_name=INSTAGRAM_MANUAL_GROUP_NAME,
                notification_title='لید جدید اینستاگرام - دستی',
            )
            completed = True
            form = InstagramManualLeadForm(initial={'instagram_page': INSTAGRAM_DEFAULT_PAGE})

    return render(request, 'core/instagram_manual_lead.html', {
        'form': form,
        'completed': completed,
    })


# Separate restricted entry links for Instagram operators. Only SHA-256 digests
# are stored in source; the link tokens themselves are not stored here.
_INSTAGRAM_OPERATOR_LINKS = {
    # Preserve the existing shared link while adding a separately issued
    # high-entropy VPN-friendly alternative for Rad. Never store raw tokens.
    'rad': (
        'cdc539a40d6cafe33dd4cfe260fb9c65d01d0384726376f92d7acbd3b5024014',
        'bac11ff2da924db9654e872df5f856ed479d495f74e50fa70cfa0cf9df9a029b',
    ),
    'laleh': 'e3f1e2df4096a639df35d4b3019c555ce5c33f02ab2e0397aa63d64c7d552471',
}


def instagram_operator_quick_lead(request, operator, token):
    """Dedicated no-login entry for authorized Instagram lead registrars."""
    import hashlib
    import hmac
    from django.core.cache import cache
    from django.http import Http404, HttpResponse
    from django.views.decorators.cache import never_cache

    allowed_digests = _INSTAGRAM_OPERATOR_LINKS.get(operator)
    if not allowed_digests:
        raise Http404()
    if isinstance(allowed_digests, str):
        allowed_digests = (allowed_digests,)
    token_digest = hashlib.sha256(token.encode()).hexdigest()
    if not any(hmac.compare_digest(token_digest, digest) for digest in allowed_digests):
        raise Http404()
    if request.method not in ('GET', 'POST'):
        return HttpResponse(status=405)
    # Resolve unique staff identity without substring matches or guessing.
    # Include the saved login name because some remote staff profiles have
    # empty first/last-name fields. Ambiguous results remain blocked.
    aliases = ('راد', 'rad') if operator == 'rad' else ('لاله', 'عباسی', 'laleh')
    matches = []
    for profile in EmployeeProfile.objects.select_related('user').filter(is_active=True, user__is_active=True):
        user = profile.user
        identity = ' '.join((user.first_name or '', user.last_name or '', user.username or ''))
        words = set(identity.replace('ي', 'ی').replace('ك', 'ک').replace('_',' ').replace('-',' ').lower().split())
        if any(alias in words for alias in aliases):
            matches.append(profile)
    if len(matches) > 1:
        # A shared surname must not break the private Laleh/Rad link.
        # Prefer the uniquely matching known full identity, then a uniquely
        # authorized Instagram registrar; otherwise fail closed.
        name_pair = ('فاطمه', 'راد') if operator == 'rad' else ('شیما', 'عباسی')
        exact = []
        for candidate in matches:
            person = (' '.join((candidate.user.first_name or '', candidate.user.last_name or ''))
                      .replace('ي', 'ی').replace('ك', 'ک').split())
            if all(token in person for token in name_pair):
                exact.append(candidate)
        if len(exact) == 1:
            matches = exact
        elif not exact:
            authorized = [candidate for candidate in matches
                          if candidate.can_register_instagram_dm_lead]
            if len(authorized) == 1:
                matches = authorized
    if len(matches) != 1:
        # Do not attribute a lead to someone else; show a useful Persian
        # diagnostic so the issue is not mistaken for a device/network bug.
        response = HttpResponse(
            '<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<body style="font:16px Tahoma;padding:28px;line-height:2;background:#f7faf8">'
            '<h2>حساب ثبت‌کننده نیاز به بررسی مدیریت دارد</h2>'
            '<p>لینک معتبر است، اما سیستم نتوانست حساب پرسنلی اختصاصی را '
            'به‌صورت یکتا شناسایی کند. اطلاعاتی ارسال نشده است. '
            'لطفاً با مدیر سامانه تماس بگیرید. (خطای ۵۰۳)</p>'
            '</body></html>', status=503, content_type='text/html; charset=utf-8'
        )
        response['Cache-Control']='no-store'
        return response
    staff = matches[0]
    # Keep the security throttle, but avoid blocking legitimate staff after
    # 40 manual entries (including invalid submissions) in a busy hour.
    # The operator link remains authenticated by its high-entropy token + CSRF.
    blocked = False
    if request.method == 'POST':
        client_ip = (request.META.get('REMOTE_ADDR') or 'unknown')[:80]
        throttle_key = 'instagram-quick:' + hashlib.sha256((operator + ':' + client_ip).encode()).hexdigest()
        attempts = cache.get(throttle_key, 0)
        blocked = attempts >= 120
        if not blocked:
            cache.set(throttle_key, attempts + 1, timeout=3600)
    post_data = None
    if request.method == 'POST':
        post_data = request.POST.copy()
        post_data['consent'] = 'on'
        if not post_data.get('instagram_page'):
            post_data['instagram_page'] = INSTAGRAM_DEFAULT_PAGE
    form = InstagramManualLeadForm(post_data, initial={'instagram_page': INSTAGRAM_DEFAULT_PAGE})
    completed = False
    lead_id = None
    assigned = False
    if blocked:
        form.add_error(None, 'تعداد تلاش‌های ثبت در این ساعت بیش از حد مجاز است. '
                             'اطلاعات شما حفظ شده؛ کمی بعد دوباره ارسال کنید. (خطای ۴۲۹)')
    elif request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        page_slug, page_label = _instagram_page_source(data.get('instagram_page'))
        staff_name = staff.user.get_full_name() or staff.user.username
        try:
            # A failed routing/notification step must not leave a partially
            # created lead that fails as a duplicate when the operator retries.
            with transaction.atomic():
                lead = ReferralLead.objects.create(
                    referrer=_instagram_source_profile(),
                    full_name=data['full_name'].strip(),
                    phone=data['phone'],
                    interested_service=(data.get('interested_service') or '').strip(),
                    status='new',
                    source='panel',
                    source_url='instagram/operator/' + operator + '/',
                    notes=f'اینستاگرام - دستی | پیج: {page_label} | [instagram_page:{page_slug}] | ثبت از دایرکت توسط {staff_name}',
                    created_by=staff.user,
                )
                assignment = _assign_instagram_lead(
                    lead,
                    group_name=INSTAGRAM_MANUAL_GROUP_NAME,
                    notification_title='لید جدید اینستاگرام - دستی',
                )
                lead_id = lead.pk
                assigned = assignment is not None
        except DuplicateLeadError:
            form.add_error('phone', LEAD_DUPLICATE_MESSAGE)
        else:
            completed = True
            form = InstagramManualLeadForm(initial={'instagram_page': INSTAGRAM_DEFAULT_PAGE})
    # For quick links, always return an explicit result and preserve submitted data
    # on validation failure; do not modify the authenticated CRM intake.
    if request.method == 'POST' and not completed and not form.errors:
        form.add_error(None, 'ثبت تایید نشد؛ لطفا اطلاعات را بررسی کنید و دوباره تلاش کنید.')
    response = render(request, 'core/instagram_manual_lead.html', {
        'form': form, 'completed': completed,
        'operator_quick_link': True, 'operator_name': staff.user.get_full_name() or staff.user.username,
        'lead_reference': lead_id, 'lead_assigned': assigned,
    }, status=429 if blocked else 200)
    response['Cache-Control'] = 'no-store'
    response['Referrer-Policy'] = 'no-referrer'
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response
