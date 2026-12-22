from django.conf import settings
from django.db import models
from django.core.validators import MaxLengthValidator


class PhoneAssistantKnowledge(models.Model):
    """Private, reviewed knowledge. Approved records only may be used by an assistant."""
    SCOPES=[('all','مشترک'),('rose','رز'),('yasaman','یاسمن'),('camellia','کاملیا')]
    STATE=[('draft','پیش‌نویس'),('approved','تأییدشده'),('archived','بایگانی')]
    assistant=models.CharField(max_length=12,choices=SCOPES,default='all')
    question=models.CharField(max_length=220)
    answer=models.TextField(validators=[MaxLengthValidator(2400)])
    status=models.CharField(max_length=12,choices=STATE,default='draft',db_index=True)
    updated_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True,blank=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        ordering=['-updated_at','-pk']


class PhoneAssistantProspect(models.Model):
    """Outbound list preparation; storage alone never initiates a call or an SMS."""
    STATUS=[('review','نیاز به بررسی رضایت'),('ready','آمادهٔ بررسی تماس'),('calling','در حال تماس'),('unanswered','بی‌پاسخ'),('declined','عدم تمایل'),('interested','علاقه‌مند'),('transferred','ارجاع به همکار'),('booked','نوبت ثبت شد'),('failed','ناموفق'),('cancelled','متوقف')]
    SMS=[('not_asked','پرسیده نشده'),('declined','رد شد'),('consented','رضایت ثبت شد'),('sent','ارسال شد'),('failed','ناموفق')]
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
    class Meta:
        ordering=['-created_at','-pk']
