from datetime import timedelta
from decimal import Decimal

from django.db import connection, models, transaction
from django.db.models import Q
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.utils import timezone


class Country(models.Model):
    """Operational market/country configuration for the shared Green Life app."""
    LANGUAGE_CHOICES=[
        ('fa','فارسی'),
        ('tr','Türkçe'),
        ('en','English'),
        ('ar','العربية'),
    ]
    code=models.CharField(max_length=2,unique=True,db_index=True)
    name_english=models.CharField(max_length=80)
    name_local=models.CharField(max_length=80)
    flag_emoji=models.CharField(max_length=8,blank=True)
    primary_language=models.CharField(max_length=5,choices=LANGUAGE_CHOICES,default='fa')
    secondary_language=models.CharField(max_length=5,choices=LANGUAGE_CHOICES,blank=True)
    currency_code=models.CharField(max_length=3,default='IRR')
    currency_symbol=models.CharField(max_length=12,blank=True)
    timezone=models.CharField(max_length=64,default='Asia/Tehran')
    phone_prefix=models.CharField(max_length=8,blank=True)
    is_active=models.BooleanField(default=True,db_index=True)
    sort_order=models.PositiveSmallIntegerField(default=100)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['sort_order','name_english','code']

    def save(self,*args,**kwargs):
        self.code=(self.code or '').strip().upper()
        self.currency_code=(self.currency_code or '').strip().upper()
        return super().save(*args,**kwargs)

    def __str__(self):
        flag=f'{self.flag_emoji} ' if self.flag_emoji else ''
        return f'{flag}{self.name_local or self.name_english}'


def default_country_pk():
    """Backward-compatible default for legacy create paths that do not send a country yet."""
    try:
        country=Country.objects.filter(code='IR',is_active=True).only('pk').first()
        return country.pk if country else None
    except Exception:
        # Migrations/bootstrap must be able to create the Country table first.
        return None


class Branch(models.Model):
    name = models.CharField(max_length=80, unique=True)
    country = models.ForeignKey(
        Country,on_delete=models.PROTECT,null=True,blank=True,default=default_country_pk,
        related_name='branches',
    )
    is_active = models.BooleanField(default=True)
    work_start = models.TimeField(default='09:00')
    work_end = models.TimeField(default='17:00')
    grace_minutes = models.PositiveSmallIntegerField(default=15)
    # Attendance geofence. Configure these per branch in Django Admin.
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    attendance_radius_m = models.PositiveIntegerField(default=150)
    address = models.CharField(max_length=300, blank=True, help_text='آدرس قابل استفاده در پیامک نوبت')
    geofence_enabled = models.BooleanField(default=False)
    def __str__(self): return self.name

class ShiftGroup(models.Model):
    name=models.CharField(max_length=100)
    branch=models.ForeignKey(Branch,on_delete=models.CASCADE,related_name='shift_groups')
    default_shift=models.ForeignKey('WorkShift',on_delete=models.SET_NULL,null=True,blank=True,related_name='default_for_groups')
    is_active=models.BooleanField(default=True)
    note=models.CharField(max_length=250,blank=True)
    def __str__(self):
        return f'{self.branch} - {self.name}'

class EmployeeProfile(models.Model):
    ROLE_CHOICES=[
        ('admin','مدیر سیستم'),
        ('internal_manager','مدیر داخلی'),
        ('manager','مدیر شعبه'),
        ('quality_control','کنترل کیفیت'),
        ('referral_supervisor','ناظر شبکه فروش'),
        ('call_center','کال‌سنتر'),
        ('consultant','مشاور'),
        ('doctor','پزشک'),
        ('receptionist','منشی'),
        ('scan_station','ایستگاه اسکن و آنالیز (غیرپرسنلی)'),
        ('employee','کارمند'),
        ('referrer','معرف مشتری'),
    ]
    user=models.OneToOneField(User,on_delete=models.CASCADE,related_name='profile')
    branch=models.ForeignKey(Branch,on_delete=models.SET_NULL,null=True,blank=True)
    country=models.ForeignKey(
        Country,on_delete=models.PROTECT,null=True,blank=True,default=default_country_pk,
        related_name='staff',
    )
    preferred_language=models.CharField(max_length=5,choices=Country.LANGUAGE_CHOICES,default='fa')
    preferred_theme=models.CharField(max_length=12,choices=[('default','پیش‌فرض استاف'),('light','روشن')],default='default')
    role=models.CharField(max_length=20,choices=ROLE_CHOICES,default='employee')
    shift_group=models.ForeignKey(ShiftGroup,on_delete=models.SET_NULL,null=True,blank=True,related_name='employees')
    job_title=models.CharField(max_length=120,blank=True)
    employee_code=models.CharField(max_length=30,blank=True,unique=True,null=True)
    phone=models.CharField(max_length=30,blank=True)
    address=models.TextField(blank=True)
    education=models.CharField(max_length=200,blank=True)
    is_insured=models.BooleanField(null=True,blank=True)
    start_date=models.DateField(null=True,blank=True)
    birth_date=models.DateField(null=True,blank=True)
    avatar=models.ImageField(upload_to='avatars/',null=True,blank=True)
    can_request_payments=models.BooleanField(default=False,help_text='اجازه ثبت درخواست پرداخت و تنخواه توسط مدیریت')
    can_execute_payments=models.BooleanField(default=False,help_text='اجازه اجرای دستور پرداخت ارجاع‌شده')
    can_manage_petty_cash=models.BooleanField(default=False,help_text='اجازه درخواست تنخواه و ثبت هزینه آن')
    can_claim_personal_expense=models.BooleanField(default=False,help_text='اجازه ثبت هزینه پرداخت‌شده از حساب شخصی برای بازپرداخت')
    can_record_skin_care=models.BooleanField(
        default=False,
        help_text='مجوز اختصاصی ثبت سهم اسکین‌کر؛ تأیید نهایی همچنان با مدیریت مالی است.',
    )
    can_register_instagram_dm_lead=models.BooleanField(
        default=False,
        help_text='اجازه ثبت دستی لیدهایی که شماره‌شان از دایرکت اینستاگرام دریافت شده است.',
    )
    remote_attendance_enabled=models.BooleanField(
        default=False,
        help_text='مجوز فردی دورکاری: ورود و خروج از راه دور بدون GPS شعبه، با ثبت استراحت. فقط برای کال‌سنتر.',
    )
    can_manage_schools=models.BooleanField(default=False,help_text='اختیار کامل مدارس شعبه بدون تأیید مدیر')
    can_send_marketing_sms=models.BooleanField(default=False,help_text='اجازه ارسال پیامک تکی و گروهی، بدون دسترسی به تنظیمات درگاه.')
    can_manage_call_center_groups=models.BooleanField(
        default=False,
        help_text='اجازه ساخت گروه‌های سراسری کال‌سنتر برای همه گل‌ها.',
    )
    can_use_sales_network=models.BooleanField(
        default=True,
        help_text='اجازه دسترسی به شبکه فروش و ثبت لید به نام شبکه شخصی.',
    )
    is_active=models.BooleanField(default=True)

    @property
    def effective_family_benefit(self):
        return self.family_benefit_versions.filter(effective_month__lte=timezone.localdate()).first()

    @property
    def is_fatemeh_rad(self):
        name=' '.join(filter(None,[self.user.first_name,self.user.last_name])).replace('\u200c',' ').strip()
        compact=' '.join(name.split())
        return 'فاطمه' in compact and 'راد' in compact

    @property
    def sales_network_enabled(self):
        # Fatemeh Rad is intentionally excluded from personal sales-network access.
        return bool(self.can_use_sales_network and not self.is_fatemeh_rad)

    @property
    def dm_lead_enabled(self):
        # Her operational role is manual Instagram-DM lead entry, not personal referrals.
        return bool(self.can_register_instagram_dm_lead or self.is_fatemeh_rad or self.role == 'quality_control')

    def __str__(self): return self.user.get_full_name() or self.user.username


class StaffCredential(models.Model):
    """Separate staff credentials for desktop and mobile access.

    Desktop authentication continues to use Django's password hash. Recoverable
    copies are encrypted only for the Super Admin credential screen.
    """
    user=models.OneToOneField(User,on_delete=models.CASCADE,related_name='staff_credential')
    mobile_pin_hash=models.CharField(max_length=128,blank=True)
    mobile_pin_cipher=models.TextField(blank=True)
    desktop_password_cipher=models.TextField(blank=True)
    mobile_pin_set_at=models.DateTimeField(null=True,blank=True)
    desktop_password_set_at=models.DateTimeField(null=True,blank=True)
    last_mobile_login=models.DateTimeField(null=True,blank=True)
    last_desktop_login=models.DateTimeField(null=True,blank=True)
    mobile_failed_attempts=models.PositiveSmallIntegerField(default=0)
    mobile_locked_until=models.DateTimeField(null=True,blank=True)
    updated_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='updated_staff_credentials'
    )
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        ordering=['user__last_name','user__first_name','user__username']
    def __str__(self):
        return f'Credentials - {self.user.get_full_name() or self.user.username}'


class ReferralProfile(models.Model):
    """A staff member or external partner who can introduce customers.

    A root profile belongs to a staff user. External members may sit at level 1
    or 2 below that root; deeper networks are rejected by ``clean`` and by the
    application forms.
    """
    SYNC_STATUS=[('local','محلی'),('pending','در صف ارسال'),('synced','همگام‌شده'),('error','خطای همگام‌سازی')]
    user=models.OneToOneField(User,on_delete=models.CASCADE,related_name='referral_profile')
    sponsor=models.ForeignKey('self',on_delete=models.PROTECT,null=True,blank=True,related_name='members')
    referral_code=models.CharField(max_length=24,unique=True,db_index=True)
    phone=models.CharField(max_length=30,blank=True)
    photo=models.ImageField(upload_to='referrals/people/%Y/%m/',null=True,blank=True)
    is_active=models.BooleanField(default=True)
    crm_id=models.CharField(max_length=120,blank=True,null=True,db_index=True)
    sync_status=models.CharField(max_length=20,choices=SYNC_STATUS,default='local',db_index=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_referral_profiles')
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        ordering=['user__last_name','user__first_name','id']
    def __str__(self): return self.user.get_full_name() or self.user.username
    @property
    def level(self):
        if not self.sponsor_id: return 0
        return 2 if self.sponsor.sponsor_id else 1
    @property
    def display_photo(self):
        if self.photo: return self.photo
        employee=getattr(self.user,'profile',None)
        return getattr(employee,'avatar',None)
    def clean(self):
        from django.core.exceptions import ValidationError
        if self.sponsor_id:
            if self.pk and self.sponsor_id==self.pk:
                raise ValidationError({'sponsor':'هر فرد نمی‌تواند معرف خودش باشد.'})
            if self.sponsor.sponsor_id and self.sponsor.sponsor.sponsor_id:
                raise ValidationError({'sponsor':'شبکه معرفی حداکثر دو سطح دارد.'})
    def save(self,*args,**kwargs):
        self.full_clean()
        return super().save(*args,**kwargs)


class CallCenterLeadGroup(models.Model):
    """Shared call-center folders visible to every flower/operator."""
    guidance = models.TextField(blank=True, default="")

    @property
    def display_guidance(self):
        from .group_guidance import default_group_guidance
        return self.guidance or default_group_guidance(self.name)

    owner=models.ForeignKey(
        EmployeeProfile,on_delete=models.SET_NULL,null=True,blank=True,
        related_name='call_center_lead_groups',
        help_text='فیلد قدیمی؛ گروه‌های کال‌سنتر از این پس سراسری هستند.',
    )
    name=models.CharField(max_length=80)
    is_default=models.BooleanField(default=False)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-is_default','name','id']
        constraints=[
            models.UniqueConstraint(fields=['name'],name='uniq_cc_group_name'),
        ]
    def __str__(self): return self.name


LEAD_DUPLICATE_WINDOW = timedelta(hours=24)
LEAD_DUPLICATE_MESSAGE = 'این شماره در ۲۴ ساعت گذشته ثبت شده است. ثبت تکراری انجام نشد؛ پس از ۲۴ ساعت امکان ثبت مجدد وجود دارد.'
_DIGIT_TRANSLATION = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


def normalize_lead_phone(raw_value):
    """Normalize lead phones so equivalent Iranian formats deduplicate together."""
    raw=str(raw_value or '').translate(_DIGIT_TRANSLATION).strip()
    compact=''.join(ch for ch in raw if ch.isdigit() or ch=='+')
    digits=''.join(ch for ch in compact if ch.isdigit())
    if compact.startswith('+') and not digits.startswith('98') and 8 <= len(digits) <= 15:
        return '+' + digits
    if len(digits)==11 and digits.startswith('09'):
        return digits
    if len(digits)==10 and digits.startswith('9'):
        return '0'+digits
    if len(digits)==12 and digits.startswith('989'):
        return '0'+digits[2:]
    if len(digits)==14 and digits.startswith('00989'):
        return '0'+digits[4:]
    if compact.startswith('+') and 10 <= len(digits) <= 15:
        return '+'+digits
    return digits or compact


def lead_phone_variants(raw_value):
    """Return historical display variants that should count as the same phone."""
    canonical=normalize_lead_phone(raw_value)
    variants={canonical} if canonical else set()
    if len(canonical)==11 and canonical.startswith('09'):
        subscriber=canonical[1:]
        variants.update({
            subscriber,
            '98'+subscriber,
            '+98'+subscriber,
            '0098'+subscriber,
        })
    return [value for value in variants if value]


class DuplicateLeadError(ValidationError):
    def __init__(self, existing_lead=None):
        self.existing_lead=existing_lead
        super().__init__(LEAD_DUPLICATE_MESSAGE)


class ReferralLead(models.Model):
    school_enrollment=models.OneToOneField('schools.FamilyEnrollment',on_delete=models.PROTECT,null=True,blank=True,related_name='lead')
    CONTACT_RESULT=[('follow_up','نیاز به پیگیری'),('appointment','نوبت ثبت شد'),('no_answer','پاسخ نداد'),('won','فروش موفق'),('sale_lost','فروش ناموفق'),('not_interested','تمایل ندارد'),('wrong_number','شماره یا مخاطب اشتباه')]
    STATUS=[
        ('new','جدید'),('contacted','تماس گرفته شد'),('appointment','نوبت ثبت شد'),
        ('visited','مراجعه کرد'),('won','فروش موفق'),('lost','ناموفق'),
    ]
    SOURCE=[('panel','ثبت در پنل'),('link','لینک اختصاصی'),('qr','QR اختصاصی'),('import','ورودی فایل')]
    SYNC_STATUS=ReferralProfile.SYNC_STATUS
    referrer=models.ForeignKey(ReferralProfile,on_delete=models.PROTECT,related_name='leads')
    country=models.ForeignKey(
        Country,on_delete=models.PROTECT,null=True,blank=True,default=default_country_pk,
        related_name='referral_leads',
    )
    preferred_language=models.CharField(max_length=5,choices=Country.LANGUAGE_CHOICES,default='fa')
    full_name=models.CharField(max_length=140)
    phone=models.CharField(max_length=30,db_index=True)
    alternate_phone=models.CharField(max_length=30,blank=True)
    initial_description=models.TextField(null=True,blank=True,editable=False)
    interested_service=models.CharField(max_length=160,blank=True)
    status=models.CharField(max_length=20,choices=STATUS,default='new',db_index=True)
    contact_result=models.CharField(max_length=20,choices=CONTACT_RESULT,blank=True,db_index=True)
    source=models.CharField(max_length=20,choices=SOURCE,default='panel')
    assigned_to=models.ForeignKey(EmployeeProfile,on_delete=models.SET_NULL,null=True,blank=True,related_name='assigned_referral_leads')
    assigned_at=models.DateTimeField(null=True,blank=True)
    group=models.ForeignKey(CallCenterLeadGroup,on_delete=models.SET_NULL,null=True,blank=True,related_name='leads')
    next_follow_up=models.DateField(null=True,blank=True)
    next_follow_up_time=models.TimeField(null=True,blank=True,help_text='ساعت تماس وعده داده‌شده؛ برای موعدهای قدیمی ممکن است ثبت نشده باشد.')
    notes=models.TextField(blank=True)
    crm_id=models.CharField(max_length=120,blank=True,null=True,db_index=True)
    sync_status=models.CharField(max_length=20,choices=SYNC_STATUS,default='local',db_index=True)
    source_url=models.URLField(max_length=500,blank=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_referral_leads')
    first_appointment_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,
        related_name='first_owned_referral_leads',
        help_text='مالک دائمی مراجعه؛ کاربری که اولین نوبت کال‌سنتر را ثبت کرده است.',
    )
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        ordering=['-created_at']
        indexes=[
            models.Index(fields=['referrer','status','-created_at'],name='reflead_ref_status_idx'),
            models.Index(fields=['assigned_at'],name='reflead_assigned_at_idx'),
            models.Index(fields=['created_at','id'],name='reflead_archive_cursor_idx'),
        ]

    @classmethod
    def recent_duplicate_for_phone(cls, phone, *, exclude_pk=None, now=None):
        canonical=normalize_lead_phone(phone)
        variants=lead_phone_variants(canonical)
        if not variants:
            return None
        qs=cls.objects.filter(
            created_at__gte=(now or timezone.now())-LEAD_DUPLICATE_WINDOW,
            school_enrollment__isnull=True,
        )
        if exclude_pk:
            qs=qs.exclude(pk=exclude_pk)
        direct=qs.filter(Q(phone__in=variants)|Q(alternate_phone__in=variants)|Q(extra_phones__phone__in=variants)).order_by('-created_at').first()
        if direct:
            return direct
        # Fallback catches legacy formatting (Persian digits, spaces, dashes)
        # without requiring a data migration.
        for lead in qs.only('id','phone','alternate_phone','created_at').order_by('-created_at'):
            if canonical in (normalize_lead_phone(lead.phone),normalize_lead_phone(lead.alternate_phone)):
                return lead
        return None

    def clean(self):
        super().clean()
        self.phone=normalize_lead_phone(self.phone)
        if self._state.adding and self.phone and not self.school_enrollment_id:
            duplicate=self.recent_duplicate_for_phone(self.phone)
            if duplicate:
                raise ValidationError({'phone':LEAD_DUPLICATE_MESSAGE})

    @property
    def contact_numbers(self):
        values=[self.phone,self.alternate_phone]
        if self.pk:
            values.extend(item.phone for item in self.extra_phones.all())
        return list(dict.fromkeys(normalize_lead_phone(value) for value in values if value))

    @property
    def registration_description(self):
        from .lead_contacts import description_text
        if self.initial_description is not None:
            return self.initial_description
        return description_text(self.interested_service,self.notes)

    def save(self,*args,**kwargs):
        # Preserve registration text before follow-up forms replace notes.
        if self.initial_description is None:
            from .lead_contacts import description_text
            original=None if self._state.adding else type(self).objects.filter(pk=self.pk).values('interested_service','notes','initial_description').first()
            self.initial_description=(
                original['initial_description'] if original and original['initial_description'] is not None
                else description_text(original['interested_service'],original['notes']) if original
                else description_text(self.interested_service,self.notes)
            )
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields']=set(kwargs['update_fields'])|{'initial_description'}
        self.phone=normalize_lead_phone(self.phone)
        # School follow-up is a distinct, consented task, unique per enrollment.
        # Never steal a same-phone commercial lead from its existing operator.
        if self.school_enrollment_id or not (self._state.adding and self.phone):
            return super().save(*args,**kwargs)

        # Serialize same-phone inserts in PostgreSQL so two simultaneous
        # submissions cannot both pass the duplicate check.
        if connection.vendor=='postgresql':
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(%s)::bigint)",
                        [f'greenlife-lead:{self.phone}'],
                    )
                duplicate=self.recent_duplicate_for_phone(self.phone)
                if duplicate:
                    raise DuplicateLeadError(duplicate)
                return super().save(*args,**kwargs)

        duplicate=self.recent_duplicate_for_phone(self.phone)
        if duplicate:
            raise DuplicateLeadError(duplicate)
        return super().save(*args,**kwargs)

    def __str__(self): return f'{self.full_name} - {self.phone}'


class LeadFollowUpLog(models.Model):
    """Immutable callback action history; each attempt remains inspectable."""
    lead=models.ForeignKey(ReferralLead,on_delete=models.CASCADE,related_name='follow_up_history')
    actor=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='lead_follow_up_actions')
    action=models.CharField(max_length=20,choices=(
        ('scheduled','ثبت موعد'),('attempt','تلاش برای تماس'),
        ('closed','پایان پیگیری'),('updated','ویرایش پیگیری'),
    ))
    result=models.CharField(max_length=20,blank=True)
    previous_date=models.DateField(null=True,blank=True)
    previous_time=models.TimeField(null=True,blank=True)
    scheduled_for=models.DateField(null=True,blank=True)
    scheduled_time=models.TimeField(null=True,blank=True)
    note=models.TextField(blank=True)
    created_at=models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering=['-created_at','-pk']
        indexes=[
            models.Index(fields=['lead','-created_at'],name='leadfollow_history_idx'),
            models.Index(fields=['actor','-created_at'],name='leadfollow_actor_idx'),
        ]


class LeadContactPhone(models.Model):
    lead=models.ForeignKey(ReferralLead,on_delete=models.CASCADE,related_name='extra_phones')
    phone=models.CharField(max_length=30,db_index=True)

    class Meta:
        ordering=['id']
        constraints=[models.UniqueConstraint(fields=['lead','phone'],name='unique_lead_contact_phone')]


class VisitAppointment(models.Model):
    visit_mode=models.CharField(max_length=10,choices=[('in_person','حضوری'),('online','آنلاین')],default='in_person',verbose_name='نوع ویزیت')
    STATUS=[
        ('booked','رزرو شده'),
        ('arrived','مراجعه کرده'),
        ('completed','انجام شد'),
        ('no_show','عدم مراجعه'),
        ('cancelled','لغو شده'),
    ]
    CARE_STAGE=[
        ('doctor','در انتظار پزشک'),
        ('consultant','در انتظار مشاور'),
        ('payment','در انتظار پرداخت'),
        ('closed','تکمیل چرخه'),
    ]
    SOURCE=[
        ('call_center','کال‌سنتر'),
        ('receptionist','منشی'),
        ('independent','نوبت واقعی خدمات خارج از چرخه'),
        ('admin','مدیریت'),
    ]
    lead=models.ForeignKey(
        ReferralLead,on_delete=models.SET_NULL,null=True,blank=True,related_name='appointments'
    )
    branch=models.ForeignKey(
        Branch,on_delete=models.PROTECT,related_name='visit_appointments'
    )
    full_name=models.CharField(max_length=140)
    phone=models.CharField(max_length=30,db_index=True)
    service=models.CharField(max_length=160,blank=True)
    appointment_date=models.DateField(db_index=True)
    appointment_time=models.TimeField()
    status=models.CharField(max_length=20,choices=STATUS,default='booked',db_index=True)
    care_stage=models.CharField(max_length=20,choices=CARE_STAGE,default='doctor',db_index=True)
    reception_arrived_at=models.DateTimeField(null=True,blank=True)
    doctor_completed_at=models.DateTimeField(null=True,blank=True,db_index=True)
    doctor_completed_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='doctor_completed_appointments'
    )
    notes=models.TextField(blank=True)
    source=models.CharField(max_length=20,choices=SOURCE,default='call_center')
    created_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_visit_appointments'
    )
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['appointment_date','appointment_time','id']
        constraints=[
            models.UniqueConstraint(
                fields=['branch','appointment_date','appointment_time'],
                condition=~models.Q(status__in=('cancelled','no_show')),
                name='uniq_active_visit_appointment_slot',
            ),
        ]
        indexes=[
            models.Index(
                fields=['branch','appointment_date','appointment_time'],
                name='visitappt_branch_day_time_idx',
            ),
            models.Index(fields=['lead','-created_at','-id'],name='visitappt_lead_latest_idx'),
        ]

    def clean(self):
        from django.core.exceptions import ValidationError
        if not self.appointment_time:
            return
        minute=self.appointment_time.minute
        if self.appointment_time.hour<9 or self.appointment_time.hour>18:
            raise ValidationError({'appointment_time':'ساعت نوبت باید بین ۰۹:۰۰ تا ۱۸:۰۰ باشد.'})
        if self.appointment_time.hour==18 and minute!=0:
            raise ValidationError({'appointment_time':'آخرین نوبت مجاز ساعت ۱۸:۰۰ است.'})
        if minute not in (0,15,30,45) or self.appointment_time.second or self.appointment_time.microsecond:
            raise ValidationError({'appointment_time':'نوبت‌ها فقط در فاصله‌های ۱۵ دقیقه‌ای ثبت می‌شوند.'})

    def save(self,*args,**kwargs):
        self.full_clean(exclude=['branch','appointment_date','appointment_time'] if kwargs.pop('_skip_slot_unique_validation',False) else None)
        result=super().save(*args,**kwargs)
        if self.lead_id and self.source=='call_center' and self.created_by_id:
            # A conditional UPDATE makes the first booking owner immutable even
            # when two requests reach the server at almost the same time.
            ReferralLead.objects.filter(
                pk=self.lead_id,first_appointment_by__isnull=True,
            ).update(first_appointment_by_id=self.created_by_id)
        return result

    def __str__(self):
        return f'{self.appointment_date} {self.appointment_time:%H:%M} - {self.full_name}'




class FarsicomReviewCase(models.Model):
    crm_id = models.CharField('کد فارسیکام', max_length=120, unique=True)
    source_record = models.JSONField('داده بایگانی بررسی‌شده')
    reason = models.TextField('علت باز ماندن')
    created_at = models.DateTimeField(auto_now_add=True)
    resolved = models.BooleanField('رفع مغایرت شد', default=False)

    def __str__(self):
        return f"{self.crm_id} · {self.source_record.get('name', '')}"


class PatientProfile(models.Model):
    """Longitudinal clinic patient record shared across appointments and care modules."""
    SEX=[('female','زن'),('male','مرد'),('other','سایر')]
    full_name=models.CharField(max_length=140)
    phone=models.CharField(max_length=30,unique=True,db_index=True)
    home_branch=models.ForeignKey(
        Branch,on_delete=models.SET_NULL,null=True,blank=True,related_name='patients'
    )
    photo=models.ImageField(upload_to='patients/photos/%Y/%m/',null=True,blank=True)
    birth_date=models.DateField(null=True,blank=True)
    sex=models.CharField(max_length=10,choices=SEX,blank=True)
    height_cm=models.DecimalField(max_digits=5,decimal_places=1,null=True,blank=True)
    neighborhood=models.CharField(max_length=120,blank=True)
    address_summary=models.CharField(max_length=220,blank=True)
    medical_history=models.TextField(blank=True)
    is_vip=models.BooleanField(default=False,db_index=True)
    crm_id=models.CharField(max_length=120,blank=True,null=True,db_index=True)
    case_number = models.CharField('شماره پرونده بایگانی', max_length=64, blank=True, null=True, db_index=True)
    landline = models.CharField('تلفن ثابت', max_length=30, blank=True, null=True)
    email = models.EmailField('ایمیل بیمار', blank=True, null=True)
    farsicom_name = models.CharField('نام در فارسیکام', max_length=140, blank=True, null=True)
    farsicom_source = models.CharField('ورودی سرنخ در فارسیکام', max_length=160, blank=True, null=True)
    farsicom_lead = models.OneToOneField(ReferralLead, on_delete=models.PROTECT, null=True, blank=True, related_name='farsicom_patient')
    farsicom_status = models.CharField(
        'خرید قبلی در فارسیکام', max_length=12, blank=True, null=True, editable=False,
        choices=[('won', 'مشتری با خرید قبلی')],
    )
    created_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_patient_profiles'
    )
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['full_name','id']
        constraints = [
            models.UniqueConstraint(fields=['crm_id'], condition=models.Q(farsicom_status='won'),
                                    name='uniq_farsicom_purchased_crm'),
            models.CheckConstraint(condition=(
                models.Q(farsicom_status__isnull=True) |
                (models.Q(farsicom_status='won', crm_id__isnull=False) & ~models.Q(crm_id=''))
            ), name='farsicom_purchase_has_crm'),
        ]

    def __str__(self):
        return self.full_name


class PatientTeamRating(models.Model):
    """Shared internal staff assessment of a patient relationship.

    Ratings are intentionally operational rather than diagnostic. Each staff
    member owns one current assessment per patient and can revise it later.
    """
    SCORE_CHOICES=[(1,'۱'),(2,'۲'),(3,'۳'),(4,'۴'),(5,'۵')]
    patient=models.ForeignKey(PatientProfile,on_delete=models.CASCADE,related_name='team_ratings')
    author=models.ForeignKey(
        User,on_delete=models.CASCADE,related_name='patient_team_ratings'
    )
    overall_score=models.PositiveSmallIntegerField(choices=SCORE_CHOICES,default=3)
    cooperation_score=models.PositiveSmallIntegerField(choices=SCORE_CHOICES,default=3)
    purchase_capacity_score=models.PositiveSmallIntegerField(choices=SCORE_CHOICES,default=3)
    tags=models.CharField(max_length=500,blank=True)
    note=models.TextField(max_length=1200,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['-updated_at','-id']
        constraints=[
            models.UniqueConstraint(fields=['patient','author'],name='uniq_patient_rating_author'),
        ]

    def __str__(self):
        return f'{self.patient} - {self.author} - {self.overall_score}'


class BodyAnalysisRecord(models.Model):
    patient=models.ForeignKey(PatientProfile,on_delete=models.CASCADE,related_name='body_analyses')
    recorded_at=models.DateTimeField(default=timezone.now,db_index=True)
    weight_kg=models.DecimalField(max_digits=6,decimal_places=2,null=True,blank=True)
    visceral_fat=models.DecimalField(max_digits=5,decimal_places=1,null=True,blank=True)
    inbody_score=models.DecimalField(max_digits=5,decimal_places=1,null=True,blank=True)
    skeletal_muscle_kg=models.DecimalField(max_digits=6,decimal_places=2,null=True,blank=True)
    body_fat_percent=models.DecimalField(max_digits=5,decimal_places=2,null=True,blank=True)
    bmi=models.DecimalField(max_digits=5,decimal_places=2,null=True,blank=True)
    measurements=models.JSONField(default=dict,blank=True)
    recorded_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='recorded_body_analyses'
    )
    created_at=models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering=['recorded_at','id']

    def __str__(self):
        return f'{self.patient} - {self.recorded_at:%Y-%m-%d}'


class PatientDietProgram(models.Model):
    appointment=models.ForeignKey(
        VisitAppointment,on_delete=models.SET_NULL,null=True,blank=True,related_name='diet_programs'
    )
    STATUS=[('active','در حال اجرا'),('completed','تکمیل شده'),('paused','متوقف شده')]
    patient=models.ForeignKey(PatientProfile,on_delete=models.CASCADE,related_name='diet_programs')
    catalog_item=models.ForeignKey('core.TreatmentCatalogItem',on_delete=models.SET_NULL,null=True,blank=True,related_name='patient_diet_programs')
    diet_name=models.CharField(max_length=160)
    recommendation_pack=models.CharField(max_length=160,blank=True)
    print_template=models.CharField(max_length=160,blank=True)
    note=models.TextField(blank=True)
    status=models.CharField(max_length=20,choices=STATUS,default='active',db_index=True)
    prescribed_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='prescribed_diet_programs'
    )
    prescribed_at=models.DateTimeField(default=timezone.now)
    completed_at=models.DateTimeField(null=True,blank=True)

    class Meta:
        ordering=['-prescribed_at','-id']


class PatientDeviceProgram(models.Model):
    appointment=models.ForeignKey(
        VisitAppointment,on_delete=models.SET_NULL,null=True,blank=True,related_name='device_programs'
    )
    STATUS=[('planned','پیشنهاد شده'),('active','در حال انجام'),('completed','تکمیل شده'),('cancelled','لغو شده')]
    patient=models.ForeignKey(PatientProfile,on_delete=models.CASCADE,related_name='device_programs')
    device_name=models.CharField(max_length=160)
    area=models.CharField(max_length=120,blank=True)
    sessions_prescribed=models.PositiveSmallIntegerField(default=1)
    sessions_completed=models.PositiveSmallIntegerField(default=0)
    note=models.TextField(blank=True)
    status=models.CharField(max_length=20,choices=STATUS,default='planned',db_index=True)
    prescribed_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='prescribed_device_programs'
    )
    prescribed_at=models.DateTimeField(default=timezone.now)

    class Meta:
        ordering=['-prescribed_at','-id']


class PatientLipolyticProgram(models.Model):
    appointment=models.ForeignKey(
        VisitAppointment,on_delete=models.SET_NULL,null=True,blank=True,related_name='lipolytic_programs'
    )
    STATUS=[('planned','پیشنهاد شده'),('active','در حال انجام'),('completed','تکمیل شده'),('cancelled','لغو شده')]
    patient=models.ForeignKey(PatientProfile,on_delete=models.CASCADE,related_name='lipolytic_programs')
    protocol_name=models.CharField(max_length=160,default='لیپولیتیک')
    area=models.CharField(max_length=120,blank=True)
    sessions_prescribed=models.PositiveSmallIntegerField(default=1)
    sessions_completed=models.PositiveSmallIntegerField(default=0)
    note=models.TextField(blank=True)
    status=models.CharField(max_length=20,choices=STATUS,default='planned',db_index=True)
    prescribed_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='prescribed_lipolytic_programs'
    )
    prescribed_at=models.DateTimeField(default=timezone.now)

    class Meta:
        ordering=['-prescribed_at','-id']


class PatientCareNote(models.Model):
    appointment=models.ForeignKey(
        VisitAppointment,on_delete=models.SET_NULL,null=True,blank=True,related_name='care_notes'
    )
    NOTE_TYPES=[('cem','CEM'),('clinical','پزشکی'),('staff','یادداشت تیم')]
    patient=models.ForeignKey(PatientProfile,on_delete=models.CASCADE,related_name='care_notes')
    author=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='patient_care_notes'
    )
    note_type=models.CharField(max_length=20,choices=NOTE_TYPES,default='staff',db_index=True)
    body=models.TextField(max_length=3000)
    created_at=models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering=['-created_at','-id']

class ConsultationPlan(models.Model):
    STATUS=[
        ('draft','در حال تنظیم'),
        ('finalized','نهایی شده'),
        ('payment_pending','در انتظار پرداخت منشی'),
        ('partial_paid','بیعانه دریافت شده'),
        ('paid','تسویه شده'),
        ('no_sale','فعلاً خرید نکرد'),
    ]
    appointment=models.OneToOneField(
        VisitAppointment,on_delete=models.CASCADE,related_name='consultation_plan'
    )
    consultant=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='consultation_plans'
    )
    status=models.CharField(max_length=24,choices=STATUS,default='draft',db_index=True)
    subtotal_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    discount_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    final_amount_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    note=models.TextField(blank=True)
    finalized_at=models.DateTimeField(null=True,blank=True)
    sent_to_reception_at=models.DateTimeField(null=True,blank=True)
    paid_at=models.DateTimeField(null=True,blank=True)
    paid_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='paid_consultation_plans'
    )
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['-updated_at','-id']

    def __str__(self):
        return f'پکیج مشاوره {self.appointment.full_name}'

    @property
    def included_items(self):
        return self.items.filter(included=True)


class ConsultationPlanItem(models.Model):
    KIND=[
        ('diet','رژیم'),
        ('device','دستگاه'),
        ('lipolytic','لیپولیتیک'),
        ('daya_package','پکیج دایا'),
        ('other','سایر'),
    ]
    SOURCE=[('doctor','پیشنهاد پزشک'),('consultant','افزوده مشاور')]
    plan=models.ForeignKey(ConsultationPlan,on_delete=models.CASCADE,related_name='items')
    kind=models.CharField(max_length=20,choices=KIND,default='other')
    source=models.CharField(max_length=20,choices=SOURCE,default='consultant')
    source_pk=models.PositiveBigIntegerField(null=True,blank=True)
    title=models.CharField(max_length=180)
    area=models.CharField(max_length=140,blank=True)
    quantity=models.PositiveSmallIntegerField(default=1)
    complimentary_sessions=models.PositiveSmallIntegerField(default=0)
    units_per_session=models.PositiveSmallIntegerField(default=1)
    unit_price_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    catalog_tariff_toman=models.DecimalField(max_digits=18,decimal_places=0,null=True,blank=True)
    device_schedule_code=models.CharField(max_length=24,blank=True,default='')
    device_quote_unit=models.CharField(max_length=12,blank=True,default='')
    included=models.BooleanField(default=True)
    note=models.TextField(blank=True)
    doctor_snapshot=models.JSONField(default=dict,blank=True)
    sort_order=models.PositiveSmallIntegerField(default=100)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['sort_order','id']

    @property
    def billable_quantity(self):
        delivered = self.quantity or 0
        complimentary = self.complimentary_sessions if self.kind == 'daya_package' else 0
        return max(0, delivered - (complimentary or 0))

    @property
    def line_total_toman(self):
        if not self.included:
            return 0
        return (self.unit_price_toman or 0) * self.billable_quantity * (self.units_per_session or 1)

class DeviceBaseTariff(models.Model):
    """Shared starting price for new device quotes (DEFINE uses twice this base)."""
    price_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    updated_at=models.DateTimeField(auto_now=True)
    updated_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='device_tariff_updates'
    )

    @classmethod
    def current(cls):
        value=cls.objects.filter(pk=1).values_list('price_toman',flat=True).first()
        return value if value is not None else Decimal('0')


class TreatmentCatalogItem(models.Model):
    CATEGORY=[
        ('diet','رژیم'),
        ('recommendation','توصیه'),
        ('device','دستگاه'),
        ('lipolytic','لیپولیتیک'),
        ('daya_package','پکیج دایا'),
        ('print_template','قالب نسخه'),
    ]
    category=models.CharField(max_length=30,choices=CATEGORY,db_index=True)
    name=models.CharField(max_length=180)
    branch=models.ForeignKey(
        Branch,on_delete=models.CASCADE,null=True,blank=True,related_name='treatment_catalog_items'
    )
    price_toman=models.DecimalField(max_digits=18,decimal_places=0,null=True,blank=True)
    unit_label=models.CharField(max_length=80,blank=True)
    notes=models.CharField(max_length=500,blank=True)
    is_active=models.BooleanField(default=True,db_index=True)
    sort_order=models.PositiveSmallIntegerField(default=100)
    created_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_treatment_catalog_items'
    )
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['category','sort_order','name','id']
        constraints=[
            models.UniqueConstraint(
                fields=['category','name','branch'],
                name='uniq_treatment_catalog_category_name_branch',
            )
        ]

    def __str__(self):
        return f'{self.get_category_display()} - {self.name}'


class ApiServerSettings(models.Model):
    """Singleton configuration shared by the Greenlife SMS and CRM clients."""
    DEFAULT_BASE_URL='http://192.168.40.33:81/gl-api'
    DEFAULT_APPOINTMENT_TEMPLATE=(
        'گرین لایف\n'
        '{name} عزیز، نوبت شما در شعبه {branch} برای تاریخ {date} '
        'ساعت {time} ثبت شد.\n02134247'
    )

    base_url=models.URLField(max_length=500,default=DEFAULT_BASE_URL)
    api_key_cipher=models.TextField(blank=True)
    is_enabled=models.BooleanField(default=False)
    timeout_seconds=models.PositiveSmallIntegerField(default=30)
    appointment_confirmation_enabled=models.BooleanField(default=False)
    appointment_message_template=models.TextField(default=DEFAULT_APPOINTMENT_TEMPLATE)
    updated_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,
        related_name='updated_api_server_settings',
    )
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name='تنظیمات API Server'
        verbose_name_plural='تنظیمات API Server'

    @classmethod
    def load(cls):
        settings,_=cls.objects.get_or_create(pk=1)
        return settings

    @property
    def is_configured(self):
        return bool(self.base_url and self.api_key_cipher)

    def __str__(self):
        return 'API Server گرین لایف'


class SmsAutomationRule(models.Model):
    """Per-event SMS configuration. New automation stays off until deliberately enabled."""
    EVENT_CHOICES = [
        ('appointment_booked','ثبت نوبت'),
        ('appointment_reminder','یادآوری نوبت'),
        ('appointment_changed','تغییر نوبت'),
        ('appointment_cancelled','لغو نوبت'),
        ('patient_arrived','مراجعه بیمار'),
        ('payment_approved','تأیید پرداخت'),
        ('payment_due','یادآوری پرداخت'),
        ('device_session_booked','رزرو جلسه دستگاه'),
        ('device_session_reminder','یادآوری جلسه دستگاه'),
        ('device_session_started','شروع جلسه دستگاه'),
        ('device_session_finished','پایان جلسه دستگاه'),
        ('treatment_followup','پیگیری پس از درمان'),
        ('lead_new','لید جدید'),
        ('lead_overdue','تأخیر در تماس با لید'),
        ('call_no_answer','نتیجه تماس ← پاسخ نداد'),
        ('call_not_interested','نتیجه تماس ← تمایل ندارد'),
        ('call_follow_up','نتیجه تماس ← نیاز به پیگیری'),
        ('call_appointment','نتیجه تماس ← نوبت داده شد'),
        ('staff_late','تأخیر حضور پرسنل'),
        ('staff_task_due','سررسید وظیفه'),
        ('internal_approval','مصوبه یا تأیید مدیریتی'),
    ]
    RECIPIENT_CHOICES = [
        ('patient','شماره بیمار / مشتری'),
        ('executive','شماره مدیریت'),
        ('internal_manager','شماره مدیر داخلی'),
        ('staff','شماره پرسنل مرتبط'),
        ('custom','شماره مشخص'),
    ]
    TIMING_CHOICES = [
        ('immediate','هم‌زمان با رویداد'),
        ('before','قبل از رویداد'),
        ('after','بعد از رویداد'),
    ]
    UNIT_CHOICES = [('minutes','دقیقه'),('hours','ساعت'),('days','روز')]
    event=models.CharField(max_length=50,choices=EVENT_CHOICES,unique=True)
    is_enabled=models.BooleanField(default=False)
    recipient=models.CharField(max_length=24,choices=RECIPIENT_CHOICES,default='patient')
    custom_number=models.CharField(max_length=20,blank=True)
    timing=models.CharField(max_length=12,choices=TIMING_CHOICES,default='immediate')
    offset=models.PositiveIntegerField(default=0)
    offset_unit=models.CharField(max_length=10,choices=UNIT_CHOICES,default='minutes')
    message_template=models.TextField(blank=True)
    updated_by=models.ForeignKey('auth.User',on_delete=models.SET_NULL,null=True,blank=True,related_name='updated_sms_rules')
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['event']

    def __str__(self):
        return self.get_event_display()


class SmsScheduledMessage(models.Model):
    """Durable dispatch queue; worker processes due rows independently of web requests."""
    STATUS_CHOICES=[('pending','در انتظار'),('sending','در حال ارسال'),('accepted','پذیرفته‌شده'),('failed','ناموفق'),('cancelled','لغوشده')]
    rule=models.ForeignKey(SmsAutomationRule,on_delete=models.PROTECT,related_name='scheduled_messages')
    event_key=models.CharField(max_length=140,unique=True,db_index=True)
    number=models.CharField(max_length=20)
    body=models.TextField()
    due_at=models.DateTimeField(db_index=True)
    status=models.CharField(max_length=12,choices=STATUS_CHOICES,default='pending',db_index=True)
    attempt_count=models.PositiveSmallIntegerField(default=0)
    error=models.CharField(max_length=300,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['due_at','id']
        indexes=[models.Index(fields=['status','due_at'],name='sms_queue_status_due_idx')]


class SmsMessageLog(models.Model):
    STATUS=[('accepted','پذیرفته‌شده'),('failed','ناموفق')]
    PURPOSE=[('test','آزمایشی'),('manual','دستی'),('appointment','تأیید نوبت')]

    number=models.CharField(max_length=20,db_index=True)
    body=models.TextField()
    purpose=models.CharField(max_length=20,choices=PURPOSE,default='manual',db_index=True)
    status=models.CharField(max_length=20,choices=STATUS,db_index=True)
    provider_ids=models.JSONField(default=list,blank=True)
    http_status=models.PositiveSmallIntegerField(null=True,blank=True)
    error_code=models.CharField(max_length=120,blank=True)
    response_payload=models.JSONField(default=dict,blank=True)
    appointment=models.ForeignKey(
        VisitAppointment,on_delete=models.SET_NULL,null=True,blank=True,
        related_name='sms_logs',
    )
    created_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,
        related_name='created_sms_messages',
    )
    created_at=models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering=['-created_at']
        indexes=[models.Index(fields=['status','-created_at'],name='sms_status_created_idx')]

    @property
    def masked_number(self):
        if len(self.number)<8:
            return self.number
        return f'{self.number[:4]}***{self.number[-4:]}'

    def __str__(self):
        return f'{self.number} - {self.get_status_display()}'


class ReferralSale(models.Model):
    STATUS=[('draft','در انتظار تأیید'),('approved','تأیید شده'),('paid','پورسانت پرداخت شد'),('cancelled','لغو شده')]
    PAYMENT_METHODS=[
        ('Pos S','Pos S'),('Pos H','Pos H'),('CC P','CC P'),
        ('CC D','CC D'),('CC S','CC S'),('LINK','LINK'),('Cash','نقدی'),
    ]
    CASH_CURRENCY=[
        ('IRT','تومان ایران'),('IRR','ریال ایران'),('USD','دلار آمریکا'),
        ('EUR','یورو'),('TRY','لیر ترکیه'),('AED','درهم امارات'),('OTHER','سایر ارزها'),
    ]
    SYNC_STATUS=ReferralProfile.SYNC_STATUS
    lead=models.OneToOneField(ReferralLead,on_delete=models.PROTECT,related_name='sale')
    sale_date=models.DateField(default=timezone.localdate)
    amount=models.DecimalField(max_digits=18,decimal_places=0)
    payment_method=models.CharField(max_length=20,choices=PAYMENT_METHODS,blank=True)
    cash_currency=models.CharField(max_length=8,choices=CASH_CURRENCY,blank=True)
    cash_amount=models.DecimalField(max_digits=18,decimal_places=2,null=True,blank=True)
    cash_exchange_rate=models.DecimalField(max_digits=18,decimal_places=2,null=True,blank=True,help_text='نرخ هر واحد ارز به تومان')
    direct_commission=models.DecimalField(max_digits=18,decimal_places=0,default=0,help_text='سهم معرف مستقیم به تومان')
    level_two_commission=models.DecimalField(max_digits=18,decimal_places=0,default=0,help_text='سهم معرف بالادستی به تومان')
    status=models.CharField(max_length=20,choices=STATUS,default='draft',db_index=True)
    note=models.TextField(blank=True)
    crm_id=models.CharField(max_length=120,blank=True,null=True,db_index=True)
    sync_status=models.CharField(max_length=20,choices=SYNC_STATUS,default='local',db_index=True)
    recorded_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='recorded_referral_sales')
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta: ordering=['-sale_date','-created_at']
    def __str__(self): return f'{self.lead} - {self.amount}'

class Task(models.Model):
    STATUS=[('todo','انجام نشده'),('doing','در حال انجام'),('done','انجام شده')]
    PRIORITY=[('low','کم'),('normal','متوسط'),('high','زیاد')]
    title=models.CharField(max_length=200)
    description=models.TextField(blank=True)
    assigned_to=models.ForeignKey(User,on_delete=models.CASCADE,related_name='tasks')
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,related_name='created_tasks')
    due_date=models.DateField(null=True,blank=True)
    status=models.CharField(max_length=10,choices=STATUS,default='todo')
    priority=models.CharField(max_length=10,choices=PRIORITY,default='normal')
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    def __str__(self): return self.title


class ExecutiveFutureIdea(models.Model):
    """Private notebook idea; no staff visibility until explicit task conversion."""
    HORIZONS=[('unscheduled','بدون تاریخ'),('month','این ماه'),('quarter','این فصل'),('year','این سال')]
    TOPICS=[('business','کسب‌وکار'),('personal','توسعه فردی'),('investment','سرمایه‌گذاری'),('other','سایر')]
    owner=models.ForeignKey(User,on_delete=models.CASCADE,related_name='executive_future_ideas')
    kind=models.CharField(max_length=8,choices=[('idea','ایده'),('note','یادداشت')],default='idea',db_index=True)
    title=models.CharField(max_length=200)
    private_details=models.TextField(blank=True,max_length=5000)
    horizon=models.CharField(max_length=16,choices=HORIZONS,default='unscheduled')
    topic=models.CharField(max_length=16,choices=TOPICS,default='business')
    converted_task=models.OneToOneField(Task,null=True,blank=True,on_delete=models.PROTECT,related_name='executive_future_idea')
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        ordering=['-created_at','-pk']
    def __str__(self): return self.title


class MeetingMinute(models.Model):
    STATUS=[('open','باز'),('closed','بسته‌شده')]
    title=models.CharField(max_length=200)
    meeting_date=models.DateField(default=timezone.localdate,db_index=True)
    start_time=models.TimeField(null=True,blank=True)
    location=models.CharField(max_length=160,blank=True)
    summary=models.TextField(blank=True)
    attendees=models.ManyToManyField(User,blank=True,related_name='attended_meeting_minutes')
    status=models.CharField(max_length=20,choices=STATUS,default='open',db_index=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,related_name='created_meeting_minutes')
    closed_at=models.DateTimeField(null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta: ordering=['-meeting_date','-created_at']
    def __str__(self): return self.title
    @property
    def progress_percent(self):
        items=list(self.action_items.all())
        if not items: return 0
        return round(sum(item.progress_percent for item in items)/len(items))


class MeetingActionItem(models.Model):
    STATUS=[
        ('todo','انجام‌نشده'),('doing','در حال انجام'),
        ('awaiting_approval','منتظر تأیید'),('done','انجام‌شده'),('blocked','متوقف'),
    ]
    PRIORITY=[('normal','عادی'),('high','مهم'),('urgent','فوری')]
    meeting=models.ForeignKey(MeetingMinute,on_delete=models.CASCADE,related_name='action_items')
    title=models.CharField(max_length=220)
    description=models.TextField(blank=True)
    assigned_to=models.ForeignKey(User,on_delete=models.PROTECT,related_name='assigned_meeting_actions')
    collaborators=models.ManyToManyField(User,blank=True,related_name='collaborating_meeting_actions')
    due_date=models.DateField(null=True,blank=True,db_index=True)
    priority=models.CharField(max_length=20,choices=PRIORITY,default='normal')
    status=models.CharField(max_length=24,choices=STATUS,default='todo',db_index=True)
    task=models.OneToOneField(Task,on_delete=models.SET_NULL,null=True,blank=True,related_name='meeting_action')
    completion_note=models.TextField(blank=True)
    approved_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='approved_meeting_actions')
    approved_at=models.DateTimeField(null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta: ordering=['status','due_date','-priority','id']
    def __str__(self): return self.title
    @property
    def is_overdue(self):
        return bool(self.due_date and self.due_date<timezone.localdate() and self.status!='done')
    @property
    def progress_percent(self):
        steps=list(self.steps.all())
        if steps:
            return round(sum(1 for step in steps if step.is_done)*100/len(steps))
        return {'todo':0,'blocked':25,'doing':50,'awaiting_approval':90,'done':100}.get(self.status,0)


class MeetingActionStep(models.Model):
    action=models.ForeignKey(MeetingActionItem,on_delete=models.CASCADE,related_name='steps')
    title=models.CharField(max_length=180)
    is_done=models.BooleanField(default=False)
    sort_order=models.PositiveSmallIntegerField(default=0)
    completed_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='completed_meeting_steps')
    completed_at=models.DateTimeField(null=True,blank=True)
    class Meta: ordering=['sort_order','id']
    def __str__(self): return self.title


class MeetingActionUpdate(models.Model):
    action=models.ForeignKey(MeetingActionItem,on_delete=models.CASCADE,related_name='updates')
    user=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,related_name='meeting_action_updates')
    previous_status=models.CharField(max_length=24,blank=True)
    new_status=models.CharField(max_length=24,choices=MeetingActionItem.STATUS)
    note=models.TextField(blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta: ordering=['-created_at']
    def __str__(self): return f'{self.action} - {self.get_new_status_display()}'

class Announcement(models.Model):
    title=models.CharField(max_length=200)
    body=models.TextField()
    branch=models.ForeignKey(Branch,on_delete=models.SET_NULL,null=True,blank=True)
    is_active=models.BooleanField(default=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    def __str__(self): return self.title

class BlackboardMessage(models.Model):
    title=models.CharField(max_length=120,default='پیام امروز')
    message=models.TextField()
    branch=models.ForeignKey(Branch,on_delete=models.SET_NULL,null=True,blank=True)
    is_active=models.BooleanField(default=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        ordering=['-updated_at']
    def __str__(self):
        scope=self.branch.name if self.branch_id else 'همه شعب'
        return f'{self.title} — {scope}'

class SOPDocument(models.Model):
    title=models.CharField(max_length=200)
    description=models.TextField(blank=True)
    branch=models.ForeignKey(Branch,on_delete=models.SET_NULL,null=True,blank=True)
    job_title=models.CharField(max_length=120,blank=True)
    file=models.FileField(upload_to='sop/',null=True,blank=True)
    content=models.TextField(blank=True)
    is_active=models.BooleanField(default=True)
    created_at=models.DateTimeField(auto_now_add=True)
    def __str__(self): return self.title

class LeaveRequest(models.Model):
    TYPE=[('annual','مرخصی استحقاقی'),('sick','مرخصی استعلاجی'),('hourly','مرخصی ساعتی'),('mission','ماموریت')]
    STATUS=[('pending','در انتظار بررسی'),('approved','تایید شده'),('rejected','رد شده')]
    user=models.ForeignKey(User,on_delete=models.CASCADE,related_name='leave_requests')
    request_type=models.CharField(max_length=20,choices=TYPE,default='annual')
    start_date=models.DateField()
    end_date=models.DateField()
    reason=models.TextField(blank=True)
    status=models.CharField(max_length=20,choices=STATUS,default='pending')
    manager_note=models.TextField(blank=True)
    reviewed_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='reviewed_leave_requests')
    created_at=models.DateTimeField(auto_now_add=True)
    def __str__(self): return f'{self.user} - {self.get_request_type_display()}'


class JobDutyTemplate(models.Model):
    title=models.CharField(max_length=140)
    branch=models.ForeignKey(Branch,on_delete=models.SET_NULL,null=True,blank=True,related_name='job_duties')
    job_title=models.CharField(max_length=120,blank=True,help_text='اگر خالی باشد برای همه سمت‌ها قابل استفاده است.')
    target_user=models.ForeignKey(
        User,on_delete=models.CASCADE,null=True,blank=True,related_name='assigned_job_duties',
        help_text='اگر انتخاب شود، این شرح وظایف فقط برای همین پرسنل نمایش داده می‌شود.',
    )
    description=models.TextField()
    is_active=models.BooleanField(default=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_job_duties')
    created_at=models.DateTimeField(auto_now_add=True)
    def __str__(self): return self.title

class Guideline(models.Model):
    AUDIENCE=[('all','همه پرسنل'),('branch','یک شعبه'),('job','یک سمت شغلی')]
    title=models.CharField(max_length=160)
    body=models.TextField()
    audience=models.CharField(max_length=20,choices=AUDIENCE,default='all')
    branch=models.ForeignKey(Branch,on_delete=models.SET_NULL,null=True,blank=True,related_name='guidelines')
    job_title=models.CharField(max_length=120,blank=True)
    is_required=models.BooleanField(default=True)
    is_active=models.BooleanField(default=True)
    published_at=models.DateTimeField(auto_now_add=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_guidelines')
    def __str__(self): return self.title

class GuidelineAcknowledgement(models.Model):
    guideline=models.ForeignKey(Guideline,on_delete=models.CASCADE,related_name='acknowledgements')
    user=models.ForeignKey(User,on_delete=models.CASCADE,related_name='guideline_acknowledgements')
    acknowledged_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['guideline','user'],name='uniq_guideline_ack')]
    def __str__(self): return f'{self.user} - {self.guideline}'


class DeviceIssue(models.Model):
    STATUS=[('new','جدید'),('reviewing','در حال بررسی'),('resolved','رفع شده')]
    reporter=models.ForeignKey(User,on_delete=models.CASCADE,related_name='reported_device_issues')
    branch=models.ForeignKey(Branch,on_delete=models.SET_NULL,null=True,blank=True,related_name='device_issues')
    device_name=models.CharField(max_length=160)
    description=models.TextField()
    status=models.CharField(max_length=20,choices=STATUS,default='new')
    manager_note=models.TextField(blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    resolved_at=models.DateTimeField(null=True,blank=True)
    resolved_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='resolved_device_issues')
    class Meta:
        ordering=['-created_at']
    def __str__(self):
        return f'{self.device_name} - {self.reporter}'

class DailyReport(models.Model):
    PROCESS=[('pending','در انتظار پردازش'),('processed','پردازش شده'),('failed','خطا')]
    user=models.ForeignKey(User,on_delete=models.CASCADE,related_name='reports')
    branch=models.ForeignKey(Branch,on_delete=models.SET_NULL,null=True,blank=True)
    text=models.TextField(blank=True)
    audio=models.FileField(upload_to='reports/%Y/%m/%d/',blank=True,null=True)
    transcript=models.TextField(blank=True)
    ai_summary=models.TextField(blank=True)
    ai_tags=models.JSONField(default=list,blank=True)
    follow_up=models.TextField(blank=True)
    manager_comment=models.CharField(max_length=300,blank=True)
    manager_comment_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='report_comments')
    manager_comment_at=models.DateTimeField(null=True,blank=True)
    process_status=models.CharField(max_length=15,choices=PROCESS,default='pending')
    # Client-generated idempotency key: prevents duplicate report/voice rows
    # when the same POST is retried or submitted twice.
    client_submission_id=models.CharField(max_length=64,unique=True,null=True,blank=True,db_index=True)
    created_at=models.DateTimeField(auto_now_add=True)
    def __str__(self): return f'{self.user} - {self.created_at:%Y-%m-%d}'

class Attendance(models.Model):
    STATUS=[('present','حاضر'),('late','تاخیر'),('absent','غایب'),('leave','مرخصی')]
    user=models.ForeignKey(User,on_delete=models.CASCADE,related_name='attendance_records')
    branch=models.ForeignKey(Branch,on_delete=models.SET_NULL,null=True,blank=True)
    date=models.DateField(default=timezone.localdate)
    check_in=models.DateTimeField(null=True,blank=True)
    check_out=models.DateTimeField(null=True,blank=True)
    break_started_at=models.DateTimeField(null=True,blank=True)
    break_total_minutes=models.PositiveIntegerField(default=0)
    status=models.CharField(max_length=12,choices=STATUS,default='present')
    note=models.CharField(max_length=250,blank=True)
    check_in_latitude=models.DecimalField(max_digits=9,decimal_places=6,null=True,blank=True)
    check_in_longitude=models.DecimalField(max_digits=9,decimal_places=6,null=True,blank=True)
    check_in_accuracy_m=models.FloatField(null=True,blank=True)
    check_in_distance_m=models.PositiveIntegerField(null=True,blank=True)
    check_in_location_status=models.CharField(max_length=20,default='legacy',choices=[
        ('verified','تأیید موقعیت'),('outside','خارج محدوده'),('low_accuracy','دقت پایین'),
        ('unavailable','موقعیت ناموجود'),('manual','ثبت دستی مدیر'),
        ('remote','دورکاری مجاز'),('legacy','قدیمی')
    ])
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['user','date'],name='uniq_attendance_user_date')]
        ordering=['-date','user__last_name']
    def __str__(self): return f'{self.user} - {self.date}'
    @property
    def worked_minutes(self):
        if not self.check_in or not self.check_out: return None
        return max(0,int((self.check_out-self.check_in).total_seconds()//60) - (self.break_total_minutes or 0))


class ScoreEvent(models.Model):
    REASON=[('attendance','حضور به‌موقع'),('task','انجام وظیفه'),('report','گزارش روزانه'),('kpi','امتیاز KPI'),('bonus','امتیاز تشویقی'),('penalty','کسر امتیاز')]
    user=models.ForeignKey(User,on_delete=models.CASCADE,related_name='score_events')
    points=models.IntegerField(default=0)
    reason=models.CharField(max_length=20,choices=REASON,default='bonus')
    description=models.CharField(max_length=250,blank=True)
    event_date=models.DateField(default=timezone.localdate)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_score_events')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-event_date','-created_at']
    def __str__(self): return f'{self.user} {self.points:+d}'

class KPIRecord(models.Model):
    user=models.ForeignKey(User,on_delete=models.CASCADE,related_name='kpi_records')
    title=models.CharField(max_length=120)
    value=models.DecimalField(max_digits=10,decimal_places=2)
    target=models.DecimalField(max_digits=10,decimal_places=2,null=True,blank=True)
    score=models.PositiveSmallIntegerField(default=0,help_text='امتیاز از ۰ تا ۱۰۰')
    period_start=models.DateField()
    period_end=models.DateField()
    note=models.TextField(blank=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_kpi_records')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-period_end','-created_at']
    def __str__(self): return f'{self.user} - {self.title}'

class FinancialTransaction(models.Model):
    SOURCE=[('crm','CRM'),('sheet','Google Sheet'),('manual','دستی')]
    ENTRY_TYPE=[('inc','درآمد'),('exp','هزینه')]
    REVIEW_STATUS=[
        ('pending','در انتظار بررسی'),('approved','تأییدشده'),
        ('needs_correction','نیازمند اصلاح'),('cancelled','ابطال‌شده'),
    ]
    ANALYSIS_STATUS=[
        ('pending','در صف تحلیل'),('processed','تحلیل‌شده'),
        ('failed','خطای تحلیل'),('skipped','تحلیل‌نشده'),
    ]
    SALE_REASON=[
        ('device_package','پکیج دستگاه'),
        ('daya_package','پکیج دایا'),
        ('lipolytic','لیپولیتیک'),
        ('skin','پوست'),
        ('skin_care','اسکین‌کر | سهم گرین‌لایف'),
        ('other','سایر'),
    ]
    SALE_ORIGIN=[
        ('afsariyeh','فروش افسریه'),
        ('branch_walk_in','مراجعه مستقیم شعبه'),
    ]
    CASH_CURRENCY=[
        ('IRR','ریال ایران'),('USD','دلار آمریکا'),('EUR','یورو'),
        ('TRY','لیر ترکیه'),('AED','درهم امارات'),('OTHER','سایر ارزها'),
    ]
    external_id=models.CharField(max_length=120,blank=True,null=True)
    source=models.CharField(max_length=20,choices=SOURCE,default='crm')
    branch=models.ForeignKey(Branch,on_delete=models.SET_NULL,null=True,blank=True,related_name='financial_transactions')
    appointment=models.ForeignKey(
        VisitAppointment,on_delete=models.PROTECT,null=True,blank=True,
        related_name='financial_transactions',
    )
    occurred_at=models.DateTimeField()
    amount=models.DecimalField(max_digits=18,decimal_places=2)
    entry_type=models.CharField(max_length=10,choices=ENTRY_TYPE,default='inc')
    payment_method=models.CharField(max_length=80,blank=True)
    cash_currency=models.CharField(max_length=8,choices=CASH_CURRENCY,blank=True)
    cash_amount=models.DecimalField(max_digits=18,decimal_places=2,null=True,blank=True)
    cash_exchange_rate=models.DecimalField(max_digits=18,decimal_places=2,null=True,blank=True,help_text='نرخ هر واحد ارز به ریال')
    sale_reason=models.CharField(max_length=30,choices=SALE_REASON,blank=True)
    sale_origin=models.CharField(max_length=30,choices=SALE_ORIGIN,blank=True)
    service=models.CharField(max_length=160,blank=True)
    patient_ref=models.CharField(max_length=120,blank=True)
    person_name=models.CharField(max_length=160,blank=True)
    account_heading=models.CharField(max_length=120,blank=True)
    terminal_or_payee=models.CharField(max_length=160,blank=True)
    tracking_number=models.CharField(max_length=100,blank=True)
    destination_card=models.CharField(max_length=80,blank=True)
    description=models.TextField(blank=True)
    receipt_image=models.ImageField(upload_to='finance/receipts/%Y/%m/%d/',null=True,blank=True)
    receipt_original_size=models.PositiveIntegerField(default=0)
    receipt_compressed_size=models.PositiveIntegerField(default=0)
    analysis_status=models.CharField(max_length=20,choices=ANALYSIS_STATUS,default='skipped')
    receipt_analysis=models.JSONField(default=dict,blank=True)
    analysis_error=models.CharField(max_length=500,blank=True)
    analyzed_at=models.DateTimeField(null=True,blank=True)
    review_status=models.CharField(max_length=20,choices=REVIEW_STATUS,default='approved')
    recorded_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='recorded_financial_transactions')
    call_center_owner=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,
        related_name='attributed_financial_transactions',
        help_text='گل کال‌سنتر که اولین نوبت این مراجعه را ثبت کرده است.',
    )
    reviewed_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='reviewed_financial_transactions')
    reviewed_at=models.DateTimeField(null=True,blank=True)
    review_note=models.CharField(max_length=300,blank=True)
    raw_data=models.JSONField(default=dict,blank=True)
    synced_at=models.DateTimeField(auto_now=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-occurred_at']
        constraints=[
            models.UniqueConstraint(fields=['source','external_id'],name='uniq_finance_source_external',condition=models.Q(external_id__isnull=False)),
        ]
    def __str__(self): return f'{self.branch or "—"} - {self.amount}'


class SkinCareSettlement(models.Model):
    """One 50/50 skincare settlement, deposited to Green Life.

    company_share_toman is the Green Life share, not provider gross sales.
    One linked finance transaction prevents double-counting.
    """
    performer=models.ForeignKey(
        EmployeeProfile,on_delete=models.PROTECT,related_name='skin_care_settlements',
    )
    branch=models.ForeignKey(Branch,on_delete=models.PROTECT,related_name='skin_care_settlements')
    service_date=models.DateField(default=timezone.localdate,db_index=True)
    company_share_toman=models.DecimalField(max_digits=16,decimal_places=0)
    gross_equivalent_toman=models.DecimalField(max_digits=16,decimal_places=0)
    payment_method=models.CharField(max_length=30)
    tracking_number=models.CharField(max_length=100,blank=True)
    receipt_image=models.ImageField(upload_to='finance/skin_care/%Y/%m/%d/',blank=True,null=True)
    description=models.CharField(max_length=300,blank=True)
    created_by=models.ForeignKey(
        User,on_delete=models.PROTECT,related_name='entered_skin_care_settlements',
    )
    finance_transaction=models.OneToOneField(
        FinancialTransaction,on_delete=models.PROTECT,related_name='skin_care_settlement',
    )
    created_at=models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering=['-service_date','-id']

    def __str__(self):
        return f'اسکین‌کر {self.service_date} | {self.company_share_toman} تومان'


class PayrollRule(models.Model):
    COMMISSION_SOURCE=[
        ('auto','خودکار بر اساس نقش'),
        ('call_center','فروش منتسب کال‌سنتر'),
        ('recorded_sale','فروش ثبت‌شده توسط فرد'),
        ('none','بدون پورسانت'),
    ]
    profile=models.OneToOneField(
        EmployeeProfile,on_delete=models.CASCADE,related_name='payroll_rule'
    )
    base_salary_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    commission_percent=models.DecimalField(max_digits=7,decimal_places=3,default=0)
    commission_source=models.CharField(max_length=20,choices=COMMISSION_SOURCE,default='auto')
    note=models.CharField(max_length=500,blank=True)
    updated_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='updated_payroll_rules'
    )
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['profile__branch__name','profile__user__last_name','profile__user__first_name']

    def __str__(self):
        return f'حقوق - {self.profile}'


class PayrollMonthlyAdjustment(models.Model):
    family_benefits_excluded_from_bonus=models.BooleanField(default=False)
    profile=models.ForeignKey(
        EmployeeProfile,on_delete=models.CASCADE,related_name='payroll_adjustments'
    )
    month_start=models.DateField(db_index=True,help_text='روز اول ماه شمسی، ذخیره‌شده به تاریخ میلادی')
    mission_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    returned_sales_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    absence_deduction_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    late_deduction_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    bonus_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    salary_deduction_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    advance_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    insurance_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    note=models.TextField(blank=True)
    updated_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='updated_payroll_adjustments'
    )
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['-month_start','profile__user__last_name']
        constraints=[
            models.UniqueConstraint(fields=['profile','month_start'],name='uniq_payroll_adjustment_profile_month'),
        ]

    def __str__(self):
        return f'{self.profile} - {self.month_start}'


class PayrollSnapshot(models.Model):
    profile=models.ForeignKey(
        EmployeeProfile,on_delete=models.CASCADE,related_name='payroll_snapshots'
    )
    month_start=models.DateField(db_index=True)
    base_salary_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    sales_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    returned_sales_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    commission_percent=models.DecimalField(max_digits=7,decimal_places=3,default=0)
    commission_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    mission_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    bonus_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    absence_count=models.PositiveIntegerField(default=0)
    late_count=models.PositiveIntegerField(default=0)
    absence_deduction_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    late_deduction_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    salary_deduction_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    advance_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    insurance_toman=models.DecimalField(max_digits=18,decimal_places=0,default=0)
    family_marriage_rial=models.DecimalField(max_digits=18,decimal_places=0,null=True,blank=True)
    family_child_rial=models.DecimalField(max_digits=18,decimal_places=0,null=True,blank=True)
    family_fact_id=models.PositiveBigIntegerField(null=True,blank=True)
    family_rate_id=models.PositiveBigIntegerField(null=True,blank=True)
    net_salary_toman=models.DecimalField(max_digits=19,decimal_places=1,default=0)
    closed_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,related_name='closed_payroll_snapshots'
    )
    closed_at=models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering=['-month_start','profile__user__last_name']
        constraints=[
            models.UniqueConstraint(fields=['profile','month_start'],name='uniq_payroll_snapshot_profile_month'),
        ]

    def __str__(self):
        return f'بسته حقوق {self.profile} - {self.month_start}'


class IntegrationSyncLog(models.Model):
    STATUS=[('ok','موفق'),('error','خطا')]
    provider=models.CharField(max_length=30,default='crm')
    status=models.CharField(max_length=10,choices=STATUS)
    imported=models.PositiveIntegerField(default=0)
    updated=models.PositiveIntegerField(default=0)
    message=models.TextField(blank=True)
    started_at=models.DateTimeField()
    finished_at=models.DateTimeField(auto_now_add=True)
    class Meta: ordering=['-finished_at']

class WorkShift(models.Model):
    name=models.CharField(max_length=100)
    branch=models.ForeignKey(Branch,on_delete=models.CASCADE,related_name='work_shifts')
    start_time=models.TimeField()
    end_time=models.TimeField()
    grace_minutes=models.PositiveSmallIntegerField(default=15)
    report_required=models.BooleanField(default=True)
    is_active=models.BooleanField(default=True)
    def __str__(self): return f'{self.branch} - {self.name}'

class ShiftAssignment(models.Model):
    user=models.ForeignKey(User,on_delete=models.CASCADE,related_name='shift_assignments')
    shift=models.ForeignKey(WorkShift,on_delete=models.CASCADE,related_name='assignments')
    date=models.DateField()
    note=models.CharField(max_length=250,blank=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_shift_assignments')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['user','date'],name='uniq_shift_user_date')]
        ordering=['-date','user__last_name']
    def __str__(self): return f'{self.user} - {self.date} - {self.shift}'

class BranchWorkSchedule(models.Model):
    """Versioned weekly branch schedule; old dates keep their original rule."""
    WEEKDAYS=[
        (0,'دوشنبه'),(1,'سه‌شنبه'),(2,'چهارشنبه'),(3,'پنجشنبه'),
        (4,'جمعه'),(5,'شنبه'),(6,'یکشنبه'),
    ]
    branch=models.ForeignKey(Branch,on_delete=models.CASCADE,related_name='weekly_schedules')
    weekday=models.PositiveSmallIntegerField(choices=WEEKDAYS)
    is_working=models.BooleanField(default=True)
    start_time=models.TimeField(null=True,blank=True)
    end_time=models.TimeField(null=True,blank=True)
    effective_from=models.DateField(default=timezone.localdate,db_index=True)
    effective_until=models.DateField(null=True,blank=True,db_index=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_branch_work_schedules')
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        ordering=['branch__name','weekday','-effective_from']
        constraints=[models.UniqueConstraint(fields=['branch','weekday','effective_from'],name='uniq_branch_weekday_effective')]
        indexes=[models.Index(fields=['branch','weekday','effective_from'],name='branch_weekday_effect_idx')]
    def clean(self):
        from django.core.exceptions import ValidationError
        if self.is_working and (not self.start_time or not self.end_time):
            raise ValidationError('برای روز کاری، ساعت شروع و پایان الزامی است.')
        if self.effective_until and self.effective_until<self.effective_from:
            raise ValidationError('تاریخ پایان نمی‌تواند قبل از تاریخ شروع باشد.')
    def __str__(self): return f'{self.branch} - {self.get_weekday_display()}'

class EmployeeWorkSchedule(models.Model):
    """Versioned employee override for a weekday, taking priority over branch rules."""
    user=models.ForeignKey(User,on_delete=models.CASCADE,related_name='weekly_work_schedules')
    weekday=models.PositiveSmallIntegerField(choices=BranchWorkSchedule.WEEKDAYS)
    is_working=models.BooleanField(default=True)
    start_time=models.TimeField(null=True,blank=True)
    end_time=models.TimeField(null=True,blank=True)
    effective_from=models.DateField(default=timezone.localdate,db_index=True)
    effective_until=models.DateField(null=True,blank=True,db_index=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_employee_work_schedules')
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        ordering=['user__last_name','user__first_name','weekday','-effective_from']
        constraints=[models.UniqueConstraint(fields=['user','weekday','effective_from'],name='uniq_employee_weekday_effective')]
        indexes=[models.Index(fields=['user','weekday','effective_from'],name='employee_weekday_effect_idx')]
    def clean(self):
        from django.core.exceptions import ValidationError
        if self.is_working and (not self.start_time or not self.end_time):
            raise ValidationError('برای روز کاری، ساعت شروع و پایان الزامی است.')
        if self.effective_until and self.effective_until<self.effective_from:
            raise ValidationError('تاریخ پایان نمی‌تواند قبل از تاریخ شروع باشد.')
    def __str__(self): return f'{self.user} - {self.get_weekday_display()}'

class AttendanceCorrectionRequest(models.Model):
    STATUS=[('pending','در انتظار بررسی'),('approved','تایید شده'),('rejected','رد شده')]
    user=models.ForeignKey(User,on_delete=models.CASCADE,related_name='attendance_corrections')
    attendance=models.ForeignKey(Attendance,on_delete=models.SET_NULL,null=True,blank=True,related_name='correction_requests')
    date=models.DateField()
    requested_check_in=models.DateTimeField(null=True,blank=True)
    requested_check_out=models.DateTimeField(null=True,blank=True)
    reason=models.TextField()
    status=models.CharField(max_length=20,choices=STATUS,default='pending')
    manager_note=models.TextField(blank=True)
    reviewed_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='reviewed_attendance_corrections')
    created_at=models.DateTimeField(auto_now_add=True)
    reviewed_at=models.DateTimeField(null=True,blank=True)
    class Meta: ordering=['-created_at']
    def __str__(self): return f'{self.user} - {self.date} - {self.get_status_display()}'

class StaffNotification(models.Model):
    user=models.ForeignKey(User,on_delete=models.CASCADE,related_name='staff_notifications')
    title=models.CharField(max_length=160)
    message=models.TextField()
    notification_type=models.CharField(max_length=40,default='info')
    related_date=models.DateField(null=True,blank=True)
    is_read=models.BooleanField(default=False)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta: ordering=['-created_at']
    def __str__(self): return f'{self.user} - {self.title}'


class EmployeeDocument(models.Model):
    TYPE=[
        ('contract','قرارداد'),
        ('identity','مدرک هویتی'),
        ('certificate','مدرک/گواهی'),
        ('training','آموزش'),
        ('other','سایر'),
    ]
    employee=models.ForeignKey(EmployeeProfile,on_delete=models.CASCADE,related_name='documents')
    document_type=models.CharField(max_length=20,choices=TYPE,default='other')
    title=models.CharField(max_length=160)
    file=models.FileField(upload_to='personnel/%Y/%m/')
    issue_date=models.DateField(null=True,blank=True)
    expiry_date=models.DateField(null=True,blank=True)
    note=models.TextField(blank=True)
    uploaded_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='uploaded_employee_documents')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-created_at']
    def __str__(self): return f'{self.employee} - {self.title}'


class ChecklistTemplate(models.Model):
    name=models.CharField(max_length=140)
    branch=models.ForeignKey(Branch,on_delete=models.SET_NULL,null=True,blank=True,related_name='checklist_templates')
    role=models.CharField(max_length=20,choices=EmployeeProfile.ROLE_CHOICES,blank=True)
    job_title=models.CharField(max_length=120,blank=True,help_text='اگر خالی باشد برای همه سمت‌های این نقش اعمال می‌شود.')
    is_active=models.BooleanField(default=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_checklist_templates')
    created_at=models.DateTimeField(auto_now_add=True)
    def __str__(self): return self.name


class ChecklistItem(models.Model):
    template=models.ForeignKey(ChecklistTemplate,on_delete=models.CASCADE,related_name='items')
    title=models.CharField(max_length=180)
    description=models.TextField(blank=True)
    sort_order=models.PositiveSmallIntegerField(default=0)
    is_required=models.BooleanField(default=True)
    class Meta:
        ordering=['sort_order','id']
    def __str__(self): return self.title


class ChecklistCompletion(models.Model):
    user=models.ForeignKey(User,on_delete=models.CASCADE,related_name='checklist_completions')
    item=models.ForeignKey(ChecklistItem,on_delete=models.CASCADE,related_name='completions')
    date=models.DateField(default=timezone.localdate)
    is_done=models.BooleanField(default=False)
    note=models.CharField(max_length=250,blank=True)
    completed_at=models.DateTimeField(null=True,blank=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['user','item','date'],name='uniq_checklist_user_item_date')]
        ordering=['-date','item__sort_order']
    def __str__(self): return f'{self.user} - {self.item} - {self.date}'


class PersonnelAction(models.Model):
    TYPES=[('praise','تشویق'),('notice','تذکر'),('warning','اخطار'),('note','یادداشت مدیریتی')]
    user=models.ForeignKey(User,on_delete=models.CASCADE,related_name='personnel_actions')
    action_type=models.CharField(max_length=20,choices=TYPES)
    title=models.CharField(max_length=160)
    description=models.TextField()
    event_date=models.DateField(default=timezone.localdate)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,related_name='issued_personnel_actions')
    acknowledged_at=models.DateTimeField(null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta: ordering=['-event_date','-created_at']

class PerformanceGoal(models.Model):
    SCOPE=[('employee','فردی'),('branch','شعبه')]
    METRICS=[('revenue','درآمد'),('tasks','Task تکمیل‌شده'),('reports','گزارش روزانه'),('attendance','حضور به‌موقع'),('custom','سفارشی')]
    title=models.CharField(max_length=160)
    scope=models.CharField(max_length=20,choices=SCOPE)
    metric=models.CharField(max_length=20,choices=METRICS,default='custom')
    employee=models.ForeignKey(User,on_delete=models.CASCADE,null=True,blank=True,related_name='performance_goals')
    branch=models.ForeignKey(Branch,on_delete=models.CASCADE,null=True,blank=True,related_name='performance_goals')
    target=models.DecimalField(max_digits=16,decimal_places=2)
    current_value=models.DecimalField(max_digits=16,decimal_places=2,default=0)
    start_date=models.DateField()
    end_date=models.DateField()
    is_active=models.BooleanField(default=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,related_name='created_goals')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta: ordering=['-start_date']

class InternalRequest(models.Model):
    CATEGORIES=[('purchase','خرید'),('repair','تعمیر'),('it','IT'),('hr','منابع انسانی'),('finance','مالی'),('other','سایر')]
    STATUS=[('open','باز'),('doing','در حال انجام'),('done','انجام شد'),('rejected','رد شد')]
    PRIORITY=[('normal','عادی'),('high','مهم'),('urgent','فوری')]
    requester=models.ForeignKey(User,on_delete=models.CASCADE,related_name='internal_requests')
    category=models.CharField(max_length=20,choices=CATEGORIES)
    title=models.CharField(max_length=180)
    description=models.TextField()
    priority=models.CharField(max_length=20,choices=PRIORITY,default='normal')
    status=models.CharField(max_length=20,choices=STATUS,default='open')
    assigned_to=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='assigned_internal_requests')
    due_date=models.DateField(null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta: ordering=['-created_at']


class InternalMessage(models.Model):
    """Staff-to-staff messaging. recipient=NULL is the shared staff room."""
    sender=models.ForeignKey(
        User,on_delete=models.CASCADE,related_name='sent_internal_messages'
    )
    recipient=models.ForeignKey(
        User,on_delete=models.CASCADE,null=True,blank=True,related_name='received_internal_messages'
    )
    body=models.TextField(max_length=2000)
    read_at=models.DateTimeField(null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering=['created_at','id']
        indexes=[
            models.Index(fields=['recipient','read_at','-created_at'],name='imsg_rec_read_created_idx'),
            models.Index(fields=['sender','recipient','-created_at'],name='imsg_pair_created_idx'),
        ]

    @property
    def is_staff_room(self):
        return self.recipient_id is None

    def __str__(self):
        target=self.recipient.get_full_name() if self.recipient_id else 'همه پرسنل'
        return f'{self.sender} → {target}'


class PersonalNotebookEntry(models.Model):
    """Private staff notebook entry; visible only to its owner."""
    user=models.ForeignKey(
        User,on_delete=models.CASCADE,related_name='personal_notebook_entries'
    )
    body=models.TextField(max_length=2000)
    reminder_date=models.DateField(null=True,blank=True,db_index=True)
    is_pinned=models.BooleanField(default=False,db_index=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['-is_pinned','-updated_at','-id']
        indexes=[
            models.Index(fields=['user','-updated_at'],name='pnote_user_updated_idx'),
        ]

    def __str__(self):
        return f'{self.user} - {self.body[:40]}'


class AuditLog(models.Model):
    actor=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='audit_logs')
    action=models.CharField(max_length=40)
    path=models.CharField(max_length=255)
    method=models.CharField(max_length=10)
    object_type=models.CharField(max_length=80,blank=True)
    object_id=models.CharField(max_length=80,blank=True)
    summary=models.CharField(max_length=250,blank=True)
    metadata=models.JSONField(default=dict,blank=True)
    ip_address=models.GenericIPAddressField(null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-created_at']
        indexes=[models.Index(fields=['-created_at'],name='core_auditl_created_idx'),models.Index(fields=['actor','-created_at'],name='core_auditl_actor_idx')]
    def __str__(self): return f'{self.actor or "system"} {self.action} {self.path}'

class ManagementEvent(models.Model):
    EVENT_TYPES=[('meeting','جلسه'),('deadline','سررسید'),('training','آموزش'),('reminder','یادآوری'),('other','سایر')]
    title=models.CharField(max_length=180)
    event_type=models.CharField(max_length=20,choices=EVENT_TYPES,default='other')
    date=models.DateField()
    time=models.TimeField(null=True,blank=True)
    branch=models.ForeignKey(Branch,on_delete=models.SET_NULL,null=True,blank=True,related_name='management_events')
    description=models.TextField(blank=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='created_management_events')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta: ordering=['date','time','title']


class CEOScoreSnapshot(models.Model):
    date=models.DateField()
    branch=models.ForeignKey(Branch,on_delete=models.CASCADE,null=True,blank=True,related_name='ceo_score_snapshots')
    score=models.PositiveSmallIntegerField()
    people=models.PositiveSmallIntegerField()
    operations=models.PositiveSmallIntegerField()
    revenue=models.PositiveSmallIntegerField()
    discipline=models.PositiveSmallIntegerField()
    details=models.JSONField(default=dict,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-date']
        constraints=[models.UniqueConstraint(fields=['date','branch'],name='uniq_ceo_score_date_branch')]
    def __str__(self): return f'{self.date} - {self.branch or "all"} - {self.score}'


# =========================
# CAMP MODULE (v17)
# =========================
class CampSite(models.Model):
    name=models.CharField(max_length=120,default='کمپ گرین‌لایف')
    location=models.CharField(max_length=180,blank=True)
    owner_approval_threshold=models.DecimalField(max_digits=16,decimal_places=0,default=5000000,help_text='تومان')
    daily_photo_deadline=models.TimeField(default='18:00')
    is_active=models.BooleanField(default=True)
    def __str__(self): return self.name


class CampMembership(models.Model):
    ROLES=[('owner','Owner / Admin'),('supervisor','Camp Manager / Supervisor'),('worker','Worker / Staff'),('finance','Accountant / Finance')]
    site=models.ForeignKey(CampSite,on_delete=models.CASCADE,related_name='memberships')
    user=models.ForeignKey(User,on_delete=models.CASCADE,related_name='camp_memberships')
    role=models.CharField(max_length=20,choices=ROLES,default='worker')
    is_active=models.BooleanField(default=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['site','user'],name='uniq_camp_membership')]
    def __str__(self): return f'{self.user} - {self.get_role_display()}'


class CampPurchaseRequest(models.Model):
    CATEGORIES=[('food','غذا'),('material','مصالح'),('tool','ابزار'),('fuel','سوخت'),('cleaning','نظافت'),('other','متفرقه')]
    UNITS=[('kg','کیلو'),('item','عدد'),('pack','بسته'),('liter','لیتر'),('meter','متر'),('bag','کیسه')]
    URGENCY=[('normal','عادی'),('important','مهم'),('urgent','فوری')]
    STATUS=[('pending','در انتظار تأیید'),('approved','تأیید شده'),('rejected','رد شده'),('purchased','خریداری شده'),('paid','پرداخت شده')]
    site=models.ForeignKey(CampSite,on_delete=models.CASCADE,related_name='purchase_requests')
    item_name=models.CharField(max_length=160)
    category=models.CharField(max_length=20,choices=CATEGORIES)
    quantity=models.DecimalField(max_digits=12,decimal_places=2)
    unit=models.CharField(max_length=20,choices=UNITS)
    estimated_amount=models.DecimalField(max_digits=16,decimal_places=0,default=0)
    reason=models.TextField(blank=True)
    requester=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='camp_purchase_requests')
    request_date=models.DateField(default=timezone.localdate)
    urgency=models.CharField(max_length=20,choices=URGENCY,default='normal')
    status=models.CharField(max_length=20,choices=STATUS,default='pending')
    attachment=models.FileField(upload_to='camp/purchases/%Y/%m/',null=True,blank=True)
    owner_approved_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='camp_owner_approvals')
    owner_approved_at=models.DateTimeField(null=True,blank=True)
    approved_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='camp_purchase_approvals')
    approved_at=models.DateTimeField(null=True,blank=True)
    rejection_note=models.CharField(max_length=250,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta: ordering=['-request_date','-created_at']
    def __str__(self): return self.item_name
    @property
    def requires_owner_approval(self):
        threshold=self.site.owner_approval_threshold if self.site_id else 5000000
        return self.estimated_amount >= threshold


class CampInvoice(models.Model):
    PAYMENT=[('cash','نقدی'),('card','کارت'),('account','حساب'),('debt','بدهی')]
    purchase=models.OneToOneField(CampPurchaseRequest,on_delete=models.CASCADE,related_name='invoice')
    final_amount=models.DecimalField(max_digits=16,decimal_places=0)
    vendor=models.CharField(max_length=160,blank=True)
    payment_method=models.CharField(max_length=20,choices=PAYMENT,default='card')
    invoice_image=models.ImageField(upload_to='camp/invoices/%Y/%m/',null=True,blank=True)
    description=models.TextField(blank=True)
    is_paid=models.BooleanField(default=False)
    paid_at=models.DateTimeField(null=True,blank=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='camp_invoices_created')
    created_at=models.DateTimeField(auto_now_add=True)
    def __str__(self): return f'{self.purchase} - {self.final_amount}'


class CampInventoryItem(models.Model):
    CATEGORIES=CampPurchaseRequest.CATEGORIES
    UNITS=CampPurchaseRequest.UNITS
    site=models.ForeignKey(CampSite,on_delete=models.CASCADE,related_name='inventory_items')
    name=models.CharField(max_length=140)
    category=models.CharField(max_length=20,choices=CATEGORIES)
    current_stock=models.DecimalField(max_digits=12,decimal_places=2,default=0)
    unit=models.CharField(max_length=20,choices=UNITS)
    minimum_stock=models.DecimalField(max_digits=12,decimal_places=2,default=0)
    last_purchase_date=models.DateField(null=True,blank=True)
    weekly_average_consumption=models.DecimalField(max_digits=12,decimal_places=2,default=0)
    is_active=models.BooleanField(default=True)
    class Meta:
        ordering=['category','name']
        constraints=[models.UniqueConstraint(fields=['site','name'],name='uniq_camp_inventory_item')]
    def __str__(self): return self.name
    @property
    def stock_status(self):
        if self.current_stock <= 0 or (self.minimum_stock and self.current_stock <= self.minimum_stock*.5): return 'critical'
        if self.current_stock <= self.minimum_stock: return 'low'
        return 'ok'


class CampInventoryMovement(models.Model):
    TYPES=[('in','ورود'),('out','خروج')]
    item=models.ForeignKey(CampInventoryItem,on_delete=models.CASCADE,related_name='movements')
    movement_type=models.CharField(max_length=10,choices=TYPES)
    quantity=models.DecimalField(max_digits=12,decimal_places=2)
    date=models.DateField(default=timezone.localdate)
    reason=models.CharField(max_length=200)
    reference_purchase=models.ForeignKey(CampPurchaseRequest,on_delete=models.SET_NULL,null=True,blank=True,related_name='inventory_movements')
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='camp_inventory_movements')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta: ordering=['-date','-created_at']


class CampWorker(models.Model):
    ROLES=[('foreman','سرکارگر'),('mason','بنا'),('laborer','کارگر ساده'),('guard','نگهبان'),('cook','آشپز'),('gardener','باغبان'),('driver','راننده'),('other','متفرقه')]
    STATUS=[('active','فعال'),('inactive','غیرفعال'),('temporary','موقت')]
    site=models.ForeignKey(CampSite,on_delete=models.CASCADE,related_name='workers')
    full_name=models.CharField(max_length=160)
    role=models.CharField(max_length=20,choices=ROLES)
    phone=models.CharField(max_length=30,blank=True)
    referral=models.CharField(max_length=140,blank=True)
    status=models.CharField(max_length=20,choices=STATUS,default='active')
    daily_wage=models.DecimalField(max_digits=14,decimal_places=0,default=0)
    notes=models.TextField(blank=True)
    photo=models.ImageField(upload_to='camp/workers/',null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta: ordering=['full_name']
    def __str__(self): return self.full_name


class CampWorkerAttendance(models.Model):
    worker=models.ForeignKey(CampWorker,on_delete=models.CASCADE,related_name='attendance')
    date=models.DateField(default=timezone.localdate)
    is_present=models.BooleanField(default=True)
    start_time=models.TimeField(null=True,blank=True)
    end_time=models.TimeField(null=True,blank=True)
    work_done=models.TextField(blank=True)
    wage_for_day=models.DecimalField(max_digits=14,decimal_places=0,default=0)
    notes=models.TextField(blank=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='camp_worker_attendance')
    class Meta:
        ordering=['-date','worker__full_name']
        constraints=[models.UniqueConstraint(fields=['worker','date'],name='uniq_camp_worker_attendance')]


class CampProject(models.Model):
    STATUS=[('active','فعال'),('paused','متوقف'),('done','تمام‌شده')]
    site=models.ForeignKey(CampSite,on_delete=models.CASCADE,related_name='projects')
    name=models.CharField(max_length=180)
    manager=models.CharField(max_length=140,blank=True)
    start_date=models.DateField()
    status=models.CharField(max_length=20,choices=STATUS,default='active')
    progress=models.PositiveSmallIntegerField(default=0)
    estimated_cost=models.DecimalField(max_digits=16,decimal_places=0,default=0)
    actual_cost=models.DecimalField(max_digits=16,decimal_places=0,default=0)
    description=models.TextField(blank=True)
    blockers=models.TextField(blank=True)
    last_progress_date=models.DateField(null=True,blank=True)
    before_photo=models.ImageField(upload_to='camp/projects/before/',null=True,blank=True)
    during_photo=models.ImageField(upload_to='camp/projects/during/',null=True,blank=True)
    after_photo=models.ImageField(upload_to='camp/projects/after/',null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta: ordering=['status','name']
    @property
    def over_budget(self): return self.estimated_cost and self.actual_cost > self.estimated_cost


class CampDailyTask(models.Model):
    PRIORITY=[('normal','عادی'),('important','مهم'),('urgent','فوری')]
    STATUS=[('todo','انجام نشده'),('doing','در حال انجام'),('done','انجام شده'),('stopped','متوقف شده')]
    site=models.ForeignKey(CampSite,on_delete=models.CASCADE,related_name='daily_tasks')
    date=models.DateField(default=timezone.localdate)
    title=models.CharField(max_length=180)
    responsible=models.CharField(max_length=140,blank=True)
    priority=models.CharField(max_length=20,choices=PRIORITY,default='normal')
    project=models.ForeignKey(CampProject,on_delete=models.SET_NULL,null=True,blank=True,related_name='tasks')
    status=models.CharField(max_length=20,choices=STATUS,default='todo')
    description=models.TextField(blank=True)
    before_photo=models.ImageField(upload_to='camp/tasks/before/',null=True,blank=True)
    after_photo=models.ImageField(upload_to='camp/tasks/after/',null=True,blank=True)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='camp_tasks_created')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta: ordering=['-date','priority','status']


class CampFoodPlan(models.Model):
    site=models.ForeignKey(CampSite,on_delete=models.CASCADE,related_name='food_plans')
    date=models.DateField()
    meal=models.CharField(max_length=160)
    people_count=models.PositiveIntegerField(default=0)
    ingredients=models.TextField(blank=True)
    estimated_cost=models.DecimalField(max_digits=14,decimal_places=0,default=0)
    actual_cost=models.DecimalField(max_digits=14,decimal_places=0,default=0)
    responsible=models.CharField(max_length=140,blank=True)
    notes=models.TextField(blank=True)
    class Meta:
        ordering=['date']
        constraints=[models.UniqueConstraint(fields=['site','date'],name='uniq_camp_food_date')]


class CampDailyPhoto(models.Model):
    TYPES=[('project','پروژه فعال'),('work','کار انجام‌شده'),('site','محوطه کمپ'),('purchase','خرید/فاکتور'),('inventory','انبار'),('other','سایر')]
    site=models.ForeignKey(CampSite,on_delete=models.CASCADE,related_name='daily_photos')
    date=models.DateField(default=timezone.localdate)
    photo_type=models.CharField(max_length=20,choices=TYPES)
    image=models.ImageField(upload_to='camp/daily/%Y/%m/%d/')
    uploader=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='camp_daily_photos')
    project=models.ForeignKey(CampProject,on_delete=models.SET_NULL,null=True,blank=True,related_name='daily_photos')
    caption=models.CharField(max_length=220,blank=True)
    location=models.CharField(max_length=140,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta: ordering=['-date','-created_at']


class CampCommanderCheck(models.Model):
    PERIOD=[('morning','Morning Check'),('night','Night Check')]
    site=models.ForeignKey(CampSite,on_delete=models.CASCADE,related_name='commander_checks')
    date=models.DateField(default=timezone.localdate)
    period=models.CharField(max_length=10,choices=PERIOD)
    answers=models.JSONField(default=dict)
    created_by=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='camp_commander_checks')
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['site','date','period'],name='uniq_camp_commander_check')]


class WebsiteLeadIntegrationSettings(models.Model):
    """Singleton settings for inbound website leads.

    This integration is intentionally separate from ApiServerSettings, which is
    the outbound SMS/CRM connection. The website key is encrypted at rest and
    may be rotated from the Staff App by an executive administrator.
    """
    endpoint_path=models.CharField(max_length=255,default='/api/integrations/leads/')
    api_key_cipher=models.TextField(blank=True)
    is_enabled=models.BooleanField(default=False)
    last_rotated_at=models.DateTimeField(null=True,blank=True)
    updated_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,
        related_name='updated_website_lead_settings',
    )
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name='اتصال لید وب‌سایت'
        verbose_name_plural='اتصال لید وب‌سایت'

    @classmethod
    def load(cls):
        settings,_=cls.objects.get_or_create(pk=1)
        return settings

    @property
    def is_configured(self):
        return bool(self.api_key_cipher)

    def __str__(self):
        return 'اتصال لید وب‌سایت گرین لایف'


class InstagramIntegrationSettings(models.Model):
    """Secure singleton configuration for the GreenLife Instagram API integration."""
    app_id=models.CharField(max_length=80,blank=True)
    app_secret_cipher=models.TextField(blank=True)
    access_token_cipher=models.TextField(blank=True)
    verify_token_cipher=models.TextField(blank=True)
    instagram_user_id=models.CharField(max_length=120,blank=True,db_index=True)
    username=models.CharField(max_length=120,blank=True)
    token_expires_at=models.DateTimeField(null=True,blank=True)
    is_enabled=models.BooleanField(default=False)
    connected_at=models.DateTimeField(null=True,blank=True)
    updated_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,
        related_name='updated_instagram_integration_settings',
    )
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name='اتصال اینستاگرام'
        verbose_name_plural='اتصال اینستاگرام'

    @classmethod
    def load(cls):
        obj,_=cls.objects.get_or_create(pk=1)
        return obj

    @property
    def is_configured(self):
        return bool(self.app_id and self.app_secret_cipher)

    @property
    def is_connected(self):
        return bool(self.instagram_user_id and self.access_token_cipher)

    def __str__(self):
        return 'اتصال Instagram Green Life'


class InstagramWebhookEvent(models.Model):
    """Durable inbox for raw Meta webhook payloads; processing can safely be retried."""
    STATUS_CHOICES=[
        ('received','دریافت شد'),
        ('processed','پردازش شد'),
        ('ignored','نادیده گرفته شد'),
        ('error','خطا'),
    ]
    event_hash=models.CharField(max_length=64,unique=True,db_index=True)
    payload=models.JSONField(default=dict)
    status=models.CharField(max_length=12,choices=STATUS_CHOICES,default='received',db_index=True)
    error=models.CharField(max_length=500,blank=True)
    received_at=models.DateTimeField(auto_now_add=True,db_index=True)
    processed_at=models.DateTimeField(null=True,blank=True)

    class Meta:
        ordering=['-received_at','-id']

    def __str__(self):
        return f'Instagram webhook {self.id} - {self.status}'



class WhatsAppNumber(models.Model):
    STATUS_CHOICES=[
        ('pending','در انتظار اتصال'),
        ('connected','متصل'),
        ('disconnected','قطع'),
        ('error','خطا'),
    ]
    TYPE_CHOICES=[
        ('call_center','کال‌سنتر'),
        ('branch','مرکز / شعبه'),
        ('turkey','ترکیه'),
        ('management','مدیریت'),
        ('other','سایر'),
    ]
    label=models.CharField(max_length=100)
    phone_number=models.CharField(max_length=32,db_index=True)
    display_name=models.CharField(max_length=120,blank=True)
    phone_number_id=models.CharField(max_length=120,null=True,blank=True,unique=True)
    business_account_id=models.CharField(max_length=120,blank=True,db_index=True)
    number_type=models.CharField(max_length=20,choices=TYPE_CHOICES,default='branch',db_index=True)
    branch=models.ForeignKey(
        Branch,on_delete=models.SET_NULL,null=True,blank=True,
        related_name='whatsapp_numbers',
    )
    responsible=models.ForeignKey(
        EmployeeProfile,on_delete=models.SET_NULL,null=True,blank=True,
        related_name='whatsapp_numbers',
    )
    connection_status=models.CharField(
        max_length=20,choices=STATUS_CHOICES,default='pending',db_index=True,
    )
    is_active=models.BooleanField(default=True)
    quality_rating=models.CharField(max_length=40,blank=True)
    last_webhook_at=models.DateTimeField(null=True,blank=True)
    last_error=models.CharField(max_length=500,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['label','id']
        indexes=[
            models.Index(fields=['connection_status','is_active'],name='wa_num_status_active_idx'),
        ]

    def __str__(self):
        return f'{self.label} - {self.phone_number}'


class WhatsAppMessage(models.Model):
    DIRECTION_CHOICES=[('inbound','ورودی'),('outbound','خروجی')]
    OUTBOUND_MODE_CHOICES=[
        ('manual','دستی'),
        ('automation','اتوماتیک'),
        ('ai','AI'),
        ('system','سیستمی'),
    ]
    STATUS_CHOICES=[
        ('received','دریافت شد'),
        ('queued','در صف'),
        ('sent','ارسال شد'),
        ('delivered','تحویل شد'),
        ('read','خوانده شد'),
        ('failed','ناموفق'),
    ]
    whatsapp_number=models.ForeignKey(
        WhatsAppNumber,on_delete=models.CASCADE,related_name='messages',
    )
    wa_message_id=models.CharField(max_length=180,null=True,blank=True,unique=True)
    contact_phone=models.CharField(max_length=32,db_index=True)
    contact_name=models.CharField(max_length=140,blank=True)
    direction=models.CharField(max_length=12,choices=DIRECTION_CHOICES,db_index=True)
    outbound_mode=models.CharField(max_length=12,choices=OUTBOUND_MODE_CHOICES,blank=True,db_index=True)
    message_type=models.CharField(max_length=32,default='text')
    body=models.TextField(blank=True)
    status=models.CharField(max_length=20,choices=STATUS_CHOICES,default='received',db_index=True)
    is_ai=models.BooleanField(default=False)
    is_read_by_staff=models.BooleanField(default=False,db_index=True)
    sent_by=models.ForeignKey(
        User,on_delete=models.SET_NULL,null=True,blank=True,
        related_name='sent_whatsapp_messages',
    )
    metadata=models.JSONField(default=dict,blank=True)
    created_at=models.DateTimeField(auto_now_add=True,db_index=True)
    delivered_at=models.DateTimeField(null=True,blank=True)
    read_at=models.DateTimeField(null=True,blank=True)

    class Meta:
        ordering=['-created_at','-id']
        indexes=[
            models.Index(fields=['whatsapp_number','-created_at'],name='wa_msg_num_created_idx'),
            models.Index(fields=['contact_phone','-created_at'],name='wa_msg_contact_created_idx'),
        ]

    def __str__(self):
        return f'{self.get_direction_display()} {self.contact_phone}'


from .device_booking_models import (
    DeviceTypeSchedule, BranchDeviceTypeStatus, DeviceCabin,
    PhysicalDevice, DeviceSessionBooking,
)



class BulkSmsOptOut(models.Model):
    """Global marketing-SMS suppression, including inbound reply 11."""
    number=models.CharField(max_length=11,unique=True,db_index=True)
    source=models.CharField(max_length=32,default='manual')
    created_at=models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.number[:4]}***{self.number[-4:]}'


class BulkSmsCampaign(models.Model):
    """Frozen recipient snapshot with explicit executive approval."""
    STATES=[
        ('draft','پیش‌نویس'),
        ('queued','در صف'),
        ('paused','متوقف موقت'),
        ('completed','پایان‌یافته'),
        ('cancelled','لغوشده'),
    ]
    created_by=models.ForeignKey(
        User,on_delete=models.PROTECT,related_name='bulk_sms_campaigns',
    )
    body=models.TextField(max_length=600)
    segments=models.JSONField(default=list)
    combine=models.CharField(max_length=8,default='any')
    date_filter=models.JSONField(default=dict,blank=True)
    status=models.CharField(max_length=12,choices=STATES,default='draft',db_index=True)
    recipient_count=models.PositiveIntegerField(default=0)
    excluded_count=models.PositiveIntegerField(default=0)
    consent_attested=models.BooleanField(default=False)
    created_at=models.DateTimeField(auto_now_add=True)
    approved_at=models.DateTimeField(null=True,blank=True)
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        ordering=['-created_at','-id']


class BulkSmsRecipient(models.Model):
    """One row per campaign/phone; ambiguous gateway failures never auto-retry."""
    STATES=[
        ('pending','در انتظار'),('sending','در حال ارسال'),
        ('accepted','پذیرفته‌شده'),('failed','ناموفق'),
        ('skipped','حذف‌شده از ارسال'),
    ]
    campaign=models.ForeignKey(
        BulkSmsCampaign,on_delete=models.CASCADE,related_name='recipients',
    )
    number=models.CharField(max_length=11)
    status=models.CharField(max_length=12,choices=STATES,default='pending',db_index=True)
    reason=models.CharField(max_length=140,blank=True)
    attempted_at=models.DateTimeField(null=True,blank=True)
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        constraints=[
            models.UniqueConstraint(fields=['campaign','number'],name='unique_bulk_sms_campaign_number'),
        ]
        indexes=[models.Index(fields=['status','attempted_at'],name='bulk_sms_dispatch_idx')]


from .bulk_sms_automation_models import (
    BulkSmsAutomation, BulkSmsAutomationRun, BulkSmsAutomationStep, BulkSmsParticipation,
)



from .treatment_content_models import TreatmentRichContent, TreatmentRichSection, TreatmentRichMedia, TreatmentDietDayAudio
from .lead_routing_models import CallCenterRoutingDay
from .marketing_worker_models import MarketingWorkerState

from .customer_portal_models import (CustomerPortalMember, CustomerPortalOTP, CustomerServiceRequest, CustomerClubReferral, CustomerClubPoints, CustomerClubPolicy)
from .diet_tracking_models import DietMealCheckin, DietFoodChange

# Registered separately to keep the main model module stable.
from .sales_target_models import SalesTargetBand, TargetPercentPolicy

# Patient progress images use the same patient record as scan station.
from .body_progress_models import BodyProgressPhoto

from .me_sync_models import MeAccountState, MeDailyAward, MeSyncAudit

from .me_diet_models import MeMealReport
from .me_nutrition_models import MeNutritionProgress

from .intake_models import CustomerIntake, CustomerIntakePhoto, CustomerRequestEvent

from .me_members_models import MeMemberCare, MeMemberAction
from .call_plaque_models import LeadCallProfile, LeadCallSession

from .phone_rating_models import PhoneCallRating
from .assistant_queue_models import AssistantCallJob, AssistantCallQueue
from .phone_call_metric_models import PhoneCallMetric
from .daya_review_models import DayaVisitReview
from .visit_preparation_models import VisitPreparation


class CallCenterDisplayPhotoPreference(models.Model):
    alias = models.CharField(max_length=30, primary_key=True)
    profile = models.ForeignKey('EmployeeProfile', null=True, blank=True, on_delete=models.SET_NULL)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    updated_at = models.DateTimeField(auto_now=True)


class CallCenterDisplayMessage(models.Model):
    """One active, plain-text message intentionally shared on the LAN wallboard."""

    key = models.CharField(max_length=12, primary_key=True, default='main', editable=False)
    text = models.CharField(max_length=100, blank=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(key='main'), name='call_center_wall_message_singleton')]


class PhoneVoiceSample(models.Model):
    assistant = models.SlugField(max_length=12, primary_key=True)
    contents = models.BinaryField(max_length=128 * 1024)


class TelegramConsultationContext(models.Model):
    chat_key = models.CharField(max_length=64, primary_key=True)
    language = models.CharField(max_length=2, blank=True)
    topic = models.CharField(max_length=16, blank=True)
    clinic = models.CharField(max_length=16, blank=True)
    video = models.CharField(max_length=11, blank=True)
    last_message_id = models.BigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)


class InstagramRoomSnapshot(models.Model):
    """Latest verified connection receipt; does not contain customer data."""
    checked_at = models.DateTimeField()
    accounts = models.JSONField(default=dict)


# Register the internal notification models without coupling the clinical domain.
from .clinic_followup_models import ClinicFollowupReminderEvent, ClinicFollowupReminderPreference  # noqa: E402,F401

# Patient-linked proposals outside the ordinary receptionist → doctor → consultant queue.
from .independent_treatment_models import IndependentTreatmentRequest, IndependentTreatmentItem  # noqa: E402,F401

from .franchise_models import FranchiseProspect, FranchiseEvent  # noqa: E402,F401

# Registered here so Django includes the private event models in migrations.
from .private_event_models import PrivateCallCenterEvent, PrivateCallCenterGuest


class AgentOpportunity(models.Model):
    """First observation of an actionable lead. Keep contact details on the lead."""
    lead = models.OneToOneField(ReferralLead, on_delete=models.CASCADE, related_name='agent_opportunity')
    desk = models.CharField(max_length=16)
    detected_at = models.DateTimeField(db_index=True)


class AgentScanPulse(models.Model):
    """Singleton (pk=1) updated only in the same transaction as a completed scan."""
    checked_at = models.DateTimeField()


class ExecutiveDigest(models.Model):
    """One bounded, patient-free management snapshot per Tehran business date."""
    day = models.DateField(unique=True)
    captured_at = models.DateTimeField()
    payload = models.JSONField()


class AgentIntake(models.Model):
    """Acquisition receipt. Timing and current ownership come from the lead."""
    lead = models.OneToOneField(ReferralLead, on_delete=models.CASCADE, related_name='agent_intake')
    agent = models.CharField(max_length=32, db_index=True)
    fresh = models.BooleanField()


class ResearchCollaboration(models.Model):
    class Area(models.TextChoices):
        PATENT = "patent", "ثبت اختراع"
        SAFETY = "safety", "ارزیابی ایمنی"
        PRODUCTION = "production", "ساخت نمونه یا تولید"
        OTHER = "other", "همکاری دیگر"

    name = models.CharField(max_length=120)
    area = models.CharField(max_length=16, choices=Area.choices)
    experience = models.CharField(max_length=500, blank=True)
    contact = models.CharField(max_length=254)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)


class TelephoneLine(models.Model):
    """Internal inventory only; no provider or payment credentials."""
    class Kind(models.TextChoices):
        SIM = "sim", "سیم‌کارت"
        LANDLINE = "landline", "خط ثابت"
        SIP = "sip", "سیپ‌ترانک"

    class Owner(models.TextChoices):
        GREEN = "green", "زندگی سبز امروز"
        WELL = "well", "حال خوب من"
        PERSONAL = "personal", "حقیقی"

    class Center(models.TextChoices):
        CALL = "call", "کال‌سنتر"
        AFS = "afs", "افسریه"
        CAMP = "camp", "افسریه (کمپ)"
        NIAVARAN = "niavaran", "نیاوران"
        POUNAK = "pounak", "پونک"
        ISFAHAN = "isfahan", "اصفهان"
        SHARED = "shared", "مشترک"
        UNASSIGNED = "unassigned", "تخصیص‌نیافته"

    class State(models.TextChoices):
        UNKNOWN = "unknown", "نامشخص"
        ACTIVE = "active", "فعال"
        SUSPENDED = "suspended", "تعلیق"
        DISCONNECTED = "disconnected", "قطع"

    class Connection(models.TextChoices):
        UNKNOWN = "unknown", "نامشخص"
        OFF = "off", "وصل نیست"
        PENDING = "pending", "در انتظار"
        ON = "on", "وصل است"

    class Usage(models.TextChoices):
        UNKNOWN = "unknown", "نامشخص"
        UNUSED = "unused", "هنوز استفاده نشده"
        USED = "used", "استفاده شده"

    class CallTest(models.TextChoices):
        UNKNOWN = "unknown", "تست نشده"
        OK = "ok", "موفق"
        FAIL = "fail", "ناموفق"

    number = models.CharField("شماره", max_length=16, unique=True)
    kind = models.CharField("نوع خط", max_length=12, choices=Kind.choices)
    carrier = models.CharField("اپراتور", max_length=16, blank=True, choices=[("mci", "همراه اول"), ("tci", "مخابرات"), ("shatel", "شاتل"), ("mtn", "ایرانسل"), ("rightel", "رایتل"), ("other", "سایر")])
    owner = models.CharField("مالک رسمی", max_length=12, choices=Owner.choices)
    personal_owner = models.CharField("نام مالک حقیقی", max_length=120, blank=True)
    center = models.CharField("مرکز استفاده", max_length=12, choices=Center.choices, default=Center.UNASSIGNED)
    custodian = models.CharField("تحویل‌گیرنده", max_length=120, blank=True)
    custodian_center = models.CharField("مرکز تحویل‌گیرنده", max_length=12, choices=Center.choices, blank=True)
    state = models.CharField("وضعیت خط", max_length=12, choices=State.choices, default=State.UNKNOWN)
    usage = models.CharField("سابقهٔ استفاده", max_length=12, choices=Usage.choices, default=Usage.UNKNOWN)
    staff_connection = models.CharField("اتصال به استاف", max_length=10, choices=Connection.choices, default=Connection.UNKNOWN)
    assistant_connection = models.CharField("اتصال به دستیار", max_length=10, choices=Connection.choices, default=Connection.OFF)
    phone_system = models.CharField("مرکز تلفن", max_length=120, blank=True)
    inbound_test = models.CharField("نتیجهٔ تماس ورودی", max_length=8, choices=CallTest.choices, default=CallTest.UNKNOWN)
    outbound_test = models.CharField("نتیجهٔ تماس خروجی", max_length=8, choices=CallTest.choices, default=CallTest.UNKNOWN)
    tested_on = models.DateField("تاریخ تست", null=True, blank=True)
    handover_receipt = models.CharField("شمارهٔ رسید تحویل یا برگشت", max_length=100, blank=True)
    sim_returned = models.BooleanField("سیم‌کارت برگشت", default=False)
    accounts_returned = models.BooleanField("دسترسی حساب‌ها برگشت", default=False)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def owner_label(self):
        return self.personal_owner if self.owner == self.Owner.PERSONAL else self.get_owner_display()

    @property
    def needs_review(self):
        return (
            self.center == self.Center.UNASSIGNED or self.state != self.State.ACTIVE
            or self.usage == self.Usage.UNUSED
            or (self.kind == self.Kind.SIP and (
                self.inbound_test != self.CallTest.OK or self.outbound_test != self.CallTest.OK))
        )


class TelephoneLineChange(models.Model):
    line = models.ForeignKey(TelephoneLine, on_delete=models.PROTECT, related_name="changes")
    changed_at = models.DateTimeField(auto_now_add=True)
    actor_label = models.CharField(max_length=150)
    previous = models.JSONField(default=dict)
    current = models.JSONField(default=dict)


class TelephoneBill(models.Model):
    lines = models.ManyToManyField(TelephoneLine, related_name="bills", verbose_name="خط‌های تحت پوشش")
    reference = models.CharField("شناسهٔ یکتای داخلی قبض یا شارژ", max_length=120, unique=True)
    payer = models.CharField("پرداخت‌کننده", max_length=12, choices=TelephoneLine.Owner.choices)
    amount = models.PositiveBigIntegerField("مبلغ (تومان)")
    due_on = models.DateField("سررسید", null=True, blank=True)
    paid_on = models.DateField("تاریخ پرداخت", null=True, blank=True)
    receipt = models.CharField("شمارهٔ پیگیری پرداخت", max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


from .start_slimming_models import StartSlimmingIntake  # noqa: E402,F401


from .phone_assistant_desk_models import PhoneAssistantKnowledge, PhoneAssistantProspect, PhoneAssistantCallEvent, PhoneAssistantProfile, PhoneAssistantOutboundContent, PhoneAssistantContentDelivery  # noqa: E402,F401


from .creative_ideas_models import CreativeIdea, CreativeIdeaDailyMeeting  # noqa: E402,F401

from .flower_attribution_models import FlowerAttributionDecision  # noqa: E402,F401


from .device_session_survey_models import DeviceSessionSurvey  # noqa: E402,F401

from .doctor_attribution_models import DoctorAttributionDecision  # noqa: E402,F401
from .family_benefits_models import EmployeeFamilyBenefit, FamilyBenefitRate  # noqa: E402,F401
from .lipolytic_session_models import LipolyticPerformedSession  # noqa: E402,F401

from .payroll_review_models import PayrollReviewVersion  # noqa: E402,F401
from .payroll_review_models import PayrollBankAccount  # noqa: E402,F401
from .payroll_review_models import PayrollEvidenceReview  # noqa: E402,F401
from .payroll_review_models import PayrollMissionDay  # noqa: E402,F401
from .payroll_review_models import PayrollParticipation  # noqa: E402,F401
