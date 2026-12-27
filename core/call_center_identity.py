def _normalize(value):
    return ' '.join(str(value or '').strip().lower().replace('ي', 'ی').replace('ك', 'ک').split())


# Display aliases used only in call-center/lead contexts. Real staff names stay
# untouched for personnel, credentials, attendance and administrative records.
FLOWER_NAME_RULES = (
    (('flower-gandom','گندم','gandom','gandam'), 'گندم'),
    (('محمد صالحی', 'صالحی', 'salehi'), 'خورشیدی'),
    (('فاطمه بابایی', 'بابایی', 'babaei', 'babayi', 'babaee'), 'نرگس'),
    (('حدیث توانا', 'توانا', 'tavana'), 'بنفشه'),
    (('پریسا کلکلی', 'کلکلی', 'kolkoli', 'kalakali'), 'کاملیا'),
    (('شیما عباسی', 'عباسی', 'abbasi'), 'لاله'),
    (('زهرا آزادی', 'آزادی', 'ازادی', 'azadi'), 'یاسمن'),
)


def arghavan_profile():
    from django.db.models import Q
    from .models import Branch, EmployeeProfile
    import re
    branches=Branch.objects.filter(is_active=True).filter(Q(country__code="IR")|Q(country__isnull=True)).exclude(name__icontains="ارومیه").exclude(name__icontains="افسریه")
    candidates=list(EmployeeProfile.objects.filter(branch__in=branches.filter(name__icontains='پونک'),
        is_active=True,user__is_active=True).select_related('user').order_by('user_id'))
    def identity(p):
        return _normalize(' '.join((p.user.first_name,p.user.last_name,p.user.username)))
    def alias(p):
        return any(a in identity(p) for a in ('ارغوان','arghavan','arqavan','arghawan'))
    def surname(p):
        return bool(re.search(r'(?<!\w)حسینی(?!\w)',identity(p))) or any(a in identity(p) for a in ('hosseini','hoseini','hossaini','hosaini','husseini','huseini','hosseni','hoseni'))
    explicit=[p for p in candidates if alias(p)]
    if len(explicit)==1:return explicit[0]
    if explicit:return None
    matches=[p for p in candidates if surname(p)]
    human_operators=[p for p in matches if p.role=='call_center']
    if len(human_operators)==1:return human_operators[0]
    return matches[0] if len(matches)==1 else None


def finance_arghavan_id():
    """Only the uniquely resolved, active Iranian Pounak profile is eligible."""
    profile=arghavan_profile()
    if profile and profile.country_id and profile.country.code=='IR':
        return profile.user_id
    return None


def active_finance_flower_users():
    from django.contrib.auth.models import User
    from django.db.models import Q
    arghavan_id=finance_arghavan_id()
    eligible=Q(profile__role='call_center')
    if arghavan_id is not None:
        eligible |= Q(pk=arghavan_id)
    return User.objects.filter(eligible,is_active=True,profile__is_active=True,
                               profile__country__code='IR').order_by('username')


def finance_flower_display_name(value):
    user=getattr(value,'user',value)
    if user is not None and getattr(user,'pk',None) is not None and user.pk==finance_arghavan_id():
        return 'ارغوان'
    return call_center_display_name(value)


def call_center_display_name(value):
    """Return the flower alias for a call-center user/profile, with safe fallback."""
    if value is None:
        return ''

    user = getattr(value, 'user', value)
    first_name = getattr(user, 'first_name', '') or ''
    last_name = getattr(user, 'last_name', '') or ''
    username = getattr(user, 'username', '') or ''
    full_name = ' '.join(part for part in (first_name, last_name) if part).strip()
    identity = _normalize(' '.join(part for part in (full_name, username) if part))

    for aliases, flower_name in FLOWER_NAME_RULES:
        if any(_normalize(alias) in identity for alias in aliases):
            return flower_name

    return full_name or username or str(value)


def call_center_lead_stage(lead):
    """Operational wording for a lead inside call-center/Lead Hub screens.

    The database status values stay unchanged. A contacted lead with a future
    follow-up date is shown as needing another follow-up; an appointment and a
    lost lead get the business wording used by the call-center team.
    """
    if lead is None:
        return ''
    status = getattr(lead, 'status', '') or ''
    if status == 'contacted' and getattr(lead, 'next_follow_up', None):
        return 'نیاز به پیگیری مجدد'
    labels = {
        'new': 'جدید',
        'contacted': 'تماس گرفته شد',
        'appointment': 'نوبت ثبت شد',
        'visited': 'مراجعه کرد',
        'won': 'فروش موفق',
        'lost': 'تمایل به پیگیری ندارد',
    }
    if status in labels:
        return labels[status]
    try:
        return lead.get_status_display()
    except Exception:
        return status


class FlowerUserProxy:
    """User proxy that changes only the call-center display name."""
    def __init__(self, user):
        self._flower_user = user

    def __getattr__(self, name):
        return getattr(self._flower_user, name)

    @property
    def first_name(self):
        return call_center_display_name(self._flower_user)

    @property
    def last_name(self):
        return ''

    def get_full_name(self):
        return call_center_display_name(self._flower_user)

    def __str__(self):
        return call_center_display_name(self._flower_user)


class FlowerProfileProxy:
    """EmployeeProfile proxy for lead/call-center templates."""
    def __init__(self, profile):
        self._flower_profile = profile

    def __getattr__(self, name):
        return getattr(self._flower_profile, name)

    @property
    def user(self):
        return FlowerUserProxy(self._flower_profile.user)

    def __str__(self):
        return call_center_display_name(self._flower_profile)


INSTAGRAM_PAGE_LABELS = {
    'greenlifeclinics': 'Greenlifeclinics',
    'drjavaherian': 'Drjavaherian',
    'greenlife_before_after': 'Greenlife.before.after',
    'greenlife_cafe': 'Greenlife.cafe',
    'greenlife_rejim_ir': 'Greenlife.rejim.ir',
    'greenlife_camp': 'Greenlife.camp',
}


class FlowerLeadProxy:
    """Lead proxy for call-center display wording and normalized lead origins."""
    def __init__(self, lead):
        self._flower_lead = lead

    def __getattr__(self, name):
        return getattr(self._flower_lead, name)

    @property
    def assigned_to(self):
        if not self._flower_lead.assigned_to_id:
            return None
        return FlowerProfileProxy(self._flower_lead.assigned_to)

    def _is_instagram_lead(self):
        lead=self._flower_lead
        notes=str(getattr(lead,'notes','') or '').lower()
        source_url=str(getattr(lead,'source_url','') or '').lower()
        group_name=str(getattr(getattr(lead,'group',None),'name','') or '')
        ref_username=str(getattr(getattr(getattr(lead,'referrer',None),'user',None),'username','') or '').lower()
        return (
            'instagram' in source_url or '/instagram/' in source_url
            or '[instagram_page:' in notes or '[channel:instagram]' in notes
            or 'اینستاگرام' in group_name
            or ref_username in ('instagram-lead-source','lead-source-instagram')
        )

    def _is_paid_advertising(self):
        lead = self._flower_lead
        notes = str(getattr(lead, 'notes', '') or '').lower()
        source_url = str(getattr(lead, 'source_url', '') or '').lower()
        return (
            '[entry:advertising]' in notes
            or '/instagram/ads/' in source_url
            or ('/instagram/' in source_url and ('utm_medium=paid_story' in source_url
                or 'utm_medium=paid_social' in source_url or 'utm_medium=paid' in source_url))
        )

    @property
    def instagram_page_display(self):
        lead=self._flower_lead
        notes=str(getattr(lead,'notes','') or '')
        lowered=notes.lower()

        # New structured marker is the strongest source of truth.
        marker='[instagram_page:'
        if marker in lowered:
            raw=lowered.split(marker,1)[1].split(']',1)[0].strip()
            if raw in INSTAGRAM_PAGE_LABELS:
                return INSTAGRAM_PAGE_LABELS[raw]

        # Older rows store a human-readable "پیج: ..." fragment.
        human_marker='پیج:'
        if human_marker in notes:
            value=notes.split(human_marker,1)[1].split('|',1)[0].strip()
            if value:
                return value[:80]

        # Public Instagram links carry the page slug in ?source=...
        source_url=str(getattr(lead,'source_url','') or '')
        if source_url:
            try:
                from urllib.parse import parse_qs, urlparse
                slug=(parse_qs(urlparse(source_url).query).get('source') or [''])[0].strip().lower()
                if slug in INSTAGRAM_PAGE_LABELS:
                    return INSTAGRAM_PAGE_LABELS[slug]
            except (ValueError,TypeError):
                pass

        # Legacy/API Instagram rows did not persist the page name. Their official
        # Green Life source profile represents the main Greenlifeclinics page.
        if self._is_instagram_lead():
            ref_username=str(getattr(getattr(getattr(lead,'referrer',None),'user',None),'username','') or '').lower()
            if ref_username in ('instagram-lead-source','lead-source-instagram'):
                return 'Greenlifeclinics'
        return ''

    @property
    def instagram_entry_display(self):
        if not self._is_instagram_lead():
            return ''
        return 'لینک' if getattr(self._flower_lead,'source','') in ('link','qr') else 'دستی'

    def _is_beytoote_lead(self):
        lead=self._flower_lead
        source_url=str(getattr(lead,'source_url','') or '').lower()
        notes=str(getattr(lead,'notes','') or '').lower()
        return (
            '/beytoote/' in source_url
            or 'beytoote' in source_url
            or 'bitoteh' in source_url
            or 'utm_source=beytoote' in source_url
            or '"utm_source":"beytoote"' in notes
        )

    def _is_beytoote_reportage_start(self):
        if not self._is_beytoote_lead():
            return False
        lead=self._flower_lead
        source_url=str(getattr(lead,'source_url','') or '').lower()
        notes=str(getattr(lead,'notes','') or '').lower()
        return (
            'utm_medium=reportage' in source_url
            or '"utm_medium":"reportage"' in notes
        )

    @property
    def lead_group_display(self):
        lead=self._flower_lead
        group=getattr(lead,'group',None)
        raw=str(getattr(group,'name','') or '')
        if self._is_paid_advertising():
            # Ads still originate from an Instagram link; "تبلیغات" is the source column.
            return 'اینستاگرام - لینک'
        if self._is_instagram_lead():
            return f'اینستاگرام - {self.instagram_entry_display}'
        if self._is_beytoote_reportage_start():
            return 'رپورتاژ - استارت'
        if self._is_beytoote_lead():
            return 'بنر - سلامت'
        return raw or '—'

    @property
    def source_origin_display(self):
        if self._is_paid_advertising():
            return 'تبلیغات'
        page=self.instagram_page_display
        if self._is_instagram_lead():
            parts=['اینستاگرام',self.instagram_entry_display]
            if page:
                parts.append(page)
            return ' · '.join(part for part in parts if part)
        try:
            return self._flower_lead.get_source_display()
        except Exception:
            return str(getattr(self._flower_lead,'source','') or '')

    @property
    def source_page_display(self):
        """Canonical page/source label used by the Lead Hub table."""
        if self._is_paid_advertising():
            # Keep generic ads generic; tagged publisher pages display beside it.
            from .instagram_ad_attribution import advertising_source_label
            return advertising_source_label(self._flower_lead)
        if self._is_instagram_lead():
            return self.instagram_page_display or 'Greenlifeclinics'
        source_url=str(getattr(self._flower_lead,'source_url','') or '').lower()
        notes=str(getattr(self._flower_lead,'notes','') or '').lower()
        if '[entry:direct]' in notes:
            return 'ثبت مستقیم'
        if '/persian-beauty/' in source_url or '[channel:persian_beauty]' in notes:
            return 'Persian Beauty'
        if '/tr/network/' in source_url or '[market:turkey]' in notes:
            return 'Türkiye • Network'
        if self._is_beytoote_lead():
            return 'بیتوته'
        if '/aparat/' in source_url or 'aparat' in source_url:
            return 'آپارات'
        if 'greenlifeclinics.com' in source_url:
            return 'Greenlifeclinics'
        try:
            label=self._flower_lead.get_source_display()
        except Exception:
            label=''
        return label or '—'

    @property
    def notes(self):
        notes = str(getattr(self._flower_lead, 'notes', '') or '')
        if '[instagram_page:' in notes:
            before, rest = notes.split('[instagram_page:', 1)
            rest = rest.split(']', 1)[1] if ']' in rest else ''
            notes = (before.rstrip(' |') + (' | ' + rest.lstrip(' |') if rest.strip(' |') else '')).strip()
        return notes

    def get_status_display(self):
        return call_center_lead_stage(self._flower_lead)
