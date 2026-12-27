from django.conf import settings
from django.db import models
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator


ROSE_DAVOODI_KNOWLEDGE = 'rose-davoodi'
ROSE_DAVOODI_MEMBERS = ('rose', 'davoodi')


def knowledge_scope(slug):
    return ROSE_DAVOODI_KNOWLEDGE if slug in ROSE_DAVOODI_MEMBERS else slug


def applicable_knowledge_scopes(slug):
    if knowledge_scope(slug) == ROSE_DAVOODI_KNOWLEDGE:
        # Keep existing records usable without rewriting historical capture keys.
        return ('all', ROSE_DAVOODI_KNOWLEDGE, *ROSE_DAVOODI_MEMBERS)
    return ('all', slug)


class PhoneAssistantKnowledge(models.Model):
    """Private, reviewed knowledge. Approved records only may be used by an assistant."""
    SCOPES=[('all','مشترک'),(ROSE_DAVOODI_KNOWLEDGE,'رز و داوودی'),('yasaman','نیلوفر'),('camellia','کاملیا')]
    STATE=[('draft','پیش‌نویس'),('approved','تأییدشده'),('archived','بایگانی')]
    assistant=models.SlugField(max_length=12,default='all')
    question=models.CharField(max_length=220)
    answer=models.TextField(blank=True,validators=[MaxLengthValidator(2400)])
    # One irreversible, assistant-scoped digest of the generalized question, never a call/lead identifier.
    captured_key=models.CharField(max_length=64,unique=True,null=True,blank=True,editable=False)
    received_count=models.PositiveIntegerField(default=0,editable=False)
    status=models.CharField(max_length=12,choices=STATE,default='draft',db_index=True)
    updated_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True,blank=True)
    updated_at=models.DateTimeField(auto_now=True)
    def clean(self):
        if self.status=='approved' and not self.answer.strip():
            raise ValidationError({'answer':'برای تأیید، پاسخ لازم است.'})
    def get_knowledge_scope(self):return knowledge_scope(self.assistant)
    def get_assistant_display(self):
        if self.get_knowledge_scope()==ROSE_DAVOODI_KNOWLEDGE:return 'رز و داوودی'
        return assistant_label(self.assistant)
    class Meta:
        ordering=['-updated_at','-pk']


class PhoneAssistantProspect(models.Model):
    """Outbound list preparation; storage alone never initiates a call or an SMS."""
    STATUS=[('review','نیاز به بررسی رضایت'),('ready','آمادهٔ بررسی تماس'),('calling','در حال تماس'),('unanswered','بی‌پاسخ'),('declined','عدم تمایل'),('interested','علاقه‌مند'),('transferred','ارجاع به همکار'),('booked','نوبت ثبت شد'),('failed','ناموفق'),('cancelled','متوقف')]
    SMS=[('not_asked','پرسیده نشده'),('declined','رد شد'),('consented','رضایت ثبت شد'),('sent','ارسال شد'),('failed','ناموفق')]
    assistant=models.SlugField(max_length=12,default='rose',db_index=True)
    phone=models.CharField(max_length=30,unique=True)
    consent_source=models.CharField(max_length=220,blank=True)
    contact_permission=models.BooleanField(default=False)
    status=models.CharField(max_length=12,choices=STATUS,default='review',db_index=True)
    do_not_contact=models.BooleanField(default=False,db_index=True)
    outcome=models.CharField(max_length=300,blank=True)
    summary=models.TextField(blank=True,validators=[MaxLengthValidator(1600)])
    next_action=models.CharField(max_length=300,blank=True)
    attempts=models.PositiveIntegerField(default=0)
    duration_seconds=models.PositiveIntegerField(default=0)
    sms_status=models.CharField(max_length=12,choices=SMS,default='not_asked')
    recording_consent=models.BooleanField(default=False)
    recording_data=models.BinaryField(max_length=2*1024*1024,null=True,blank=True,editable=False)
    created_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    def get_assistant_display(self):return assistant_label(self.assistant)
    class Meta:
        ordering=['-created_at','-pk']


class PhoneAssistantCallEvent(models.Model):
    """One actual attempted call; attributes outcome to the assistant and local call day."""
    import uuid
    call_id=models.UUIDField(default=uuid.uuid4,unique=True,editable=False)
    prospect=models.ForeignKey(PhoneAssistantProspect,on_delete=models.PROTECT,related_name='call_events')
    assistant=models.SlugField(max_length=12,db_index=True)
    occurred_at=models.DateTimeField(db_index=True)
    answered=models.BooleanField(default=False)
    appointment=models.ForeignKey('core.VisitAppointment',on_delete=models.PROTECT,null=True,blank=True)
    sms_consent=models.BooleanField(default=False)
    sms_consent_at=models.DateTimeField(null=True,blank=True)
    whatsapp_consent=models.BooleanField(default=False)
    whatsapp_consent_at=models.DateTimeField(null=True,blank=True)
    sms_sent=models.BooleanField(default=False)
    interested=models.BooleanField(default=False)
    duration_seconds=models.PositiveIntegerField(default=0)
    recording_consent=models.BooleanField(default=False)
    recording_data=models.BinaryField(max_length=2*1024*1024,null=True,blank=True,editable=False)
    summary=models.TextField(blank=True,validators=[MaxLengthValidator(1600)])
    next_action=models.CharField(max_length=300,blank=True)
    transcription_consent=models.BooleanField(default=False)
    transcript=models.TextField(blank=True,validators=[MaxLengthValidator(16000)])
    analysis_state=models.CharField(max_length=16,choices=[('not_requested','درخواست نشده'),('pending','در انتظار تحلیل'),('complete','تحلیل آماده'),('needs_review','نیاز به بازبینی'),('failed','ناموفق')],default='not_requested')
    decline_reason=models.CharField(max_length=240,blank=True)
    def get_assistant_display(self):return assistant_label(self.assistant)
    class Meta:
        indexes=[models.Index(fields=['assistant','occurred_at'],name='voice_call_assistant_day_idx')]
        constraints=[models.CheckConstraint(condition=models.Q(recording_consent=True)|models.Q(recording_data__isnull=True),name='voice_event_record_consent'),models.CheckConstraint(condition=models.Q(sms_sent=False)|models.Q(sms_consent=True,sms_consent_at__isnull=False),name='voice_event_sms_consent'),models.CheckConstraint(condition=models.Q(transcription_consent=True)|models.Q(transcript=''),name='voice_event_text_consent'),models.CheckConstraint(condition=models.Q(answered=True)|models.Q(appointment__isnull=True,sms_sent=False,recording_data__isnull=True,interested=False,duration_seconds=0),name='voice_event_unanswered_empty')]
    def save(self,*args,**kwargs):
        # One completed call event yields a local structured summary immediately.
        # Do not rewrite a reviewed analysis on unrelated changes.
        if self._state.adding and self.analysis_state=='not_requested':
            from .phone_assistant_analysis import analyze_call
            for key,value in analyze_call(self).items():
                setattr(self,key,value)
        return super().save(*args,**kwargs)

    def clean(self):
        from django.core.exceptions import ValidationError
        if not self.answered and (self.appointment_id or self.sms_sent or self.recording_data or self.interested or self.duration_seconds):
            raise ValidationError('نتیجه تماس بی‌پاسخ معتبر نیست.')
        if self.transcript and not self.transcription_consent:
            raise ValidationError('ذخیره متن مکالمه بدون رضایت مجاز نیست.')
        if self.sms_sent and (not self.sms_consent or not self.sms_consent_at):
            raise ValidationError('ارسال پیامک بدون رضایت مجاز نیست.')
        if self.recording_data and not self.recording_consent:
            raise ValidationError('ذخیره ضبط بدون رضایت مجاز نیست.')


class PhoneAssistantProfile(models.Model):
    """Extensible desk roster. Runtime state is telemetry, not an operator toggle."""
    STATE=[('offline','غیرفعال'),('ready','آماده'),('calling','در حال تماس'),('analyzing','در حال تحلیل'),('paused','متوقف'),('error','خطا')]
    slug=models.SlugField(max_length=12,unique=True)
    name=models.CharField(max_length=40)
    role=models.CharField(max_length=120)
    sort_order=models.PositiveSmallIntegerField(default=100)
    daily_call_target=models.PositiveSmallIntegerField(default=0)
    daily_appointment_target=models.PositiveSmallIntegerField(default=0)
    runtime_state=models.CharField(max_length=12,choices=STATE,default='offline')
    heartbeat_at=models.DateTimeField(null=True,blank=True)
    state_since=models.DateTimeField(null=True,blank=True)
    class Meta:
        ordering=['sort_order','id']


def assistant_label(slug):
    label={'all':'مشترک','rose':'رز','yasaman':'نیلوفر','camellia':'کاملیا','davoodi':'داوودی'}.get(slug)
    return label or PhoneAssistantProfile.objects.filter(slug=slug).values_list('name',flat=True).first() or slug

class PhoneAssistantOutboundContent(models.Model):
    KINDS=[('website','لینک سایت'),('video','ویدئوی معرفی'),('whatsapp_link','لینک ورود به واتساپ'),('text','متن معرفی')]
    title=models.CharField(max_length=100)
    kind=models.CharField(max_length=16,choices=KINDS)
    url=models.URLField(max_length=500,blank=True)
    body=models.TextField(blank=True,validators=[MaxLengthValidator(800)])
    sms_allowed=models.BooleanField(default=False)
    whatsapp_allowed=models.BooleanField(default=False)
    whatsapp_template=models.CharField(max_length=100,blank=True)
    approved=models.BooleanField(default=False)
    updated_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True,blank=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        ordering=['-updated_at','-pk']
    def clean(self):
        from urllib.parse import urlsplit
        from django.core.exceptions import ValidationError
        if self.kind!='text' and not self.url:raise ValidationError('لینک محتوا الزامی است.')
        if self.url:
            u=urlsplit(self.url)
            if u.scheme!='https' or not u.hostname or u.username or u.password or u.hostname in ('localhost','127.0.0.1') or u.fragment:raise ValidationError('فقط لینک HTTPS عمومی و بدون اطلاعات ورود مجاز است.')
            if self.kind=='whatsapp_link' and u.hostname not in ('wa.me','api.whatsapp.com','www.whatsapp.com'):raise ValidationError('لینک رسمی واتساپ لازم است.')
        if not self.url and not self.body.strip():raise ValidationError('محتوای ارسالی لازم است.')


class PhoneAssistantContentDelivery(models.Model):
    CHANNELS=[('sms','پیامک'),('whatsapp','واتساپ')]
    STATES=[('prepared','آماده بررسی ارسال'),('blocked','متوقف'),('sent','ارسال شد'),('failed','ناموفق')]
    call=models.ForeignKey(PhoneAssistantCallEvent,on_delete=models.PROTECT,related_name='content_deliveries')
    content=models.ForeignKey(PhoneAssistantOutboundContent,on_delete=models.PROTECT)
    channel=models.CharField(max_length=10,choices=CHANNELS)
    status=models.CharField(max_length=12,choices=STATES,default='prepared')
    consent_at=models.DateTimeField()
    payload=models.JSONField(default=dict,editable=False)
    created_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['call','content','channel'],name='voice_content_one_per_call_channel')]
        ordering=['-created_at','-pk']
