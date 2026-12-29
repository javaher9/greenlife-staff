from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


class IntakeStatus(models.TextChoices):
    READY = 'ready', 'فرم اولیه ارسال نشده'
    LINK_READY = 'link_ready', 'لینک خصوصی آماده است · ارسال نشده'
    QR_READY = 'qr_ready', 'کد QR فرم در مطب آماده است'
    QR_STARTED = 'qr_started', 'تکمیل فرم در مطب شروع شده'
    PENDING = 'pending', 'در حال ارسال پیامک فرم اولیه'
    SENT = 'sent', 'درگاه پیامک لینک فرم را پذیرفت'
    STARTED = 'started', 'تکمیل فرم اولیه شروع شده'
    COMPLETE = 'complete', 'فرم اولیه تکمیل شد'
    EXPIRED = 'expired', 'لینک فرم اولیه منقضی شد'
    FAILED = 'failed', 'ارسال لینک فرم اولیه ناموفق بود'

    @property
    def resend(self):
        return self in (self.SENT, self.STARTED)

    @property
    def button_label(self):
        if self.resend:
            return 'ارسال مجدد لینک فرم اولیه'
        if self == self.EXPIRED:
            return 'ارسال لینک تازهٔ فرم اولیه'
        if self == self.FAILED:
            return 'تلاش دوباره برای ارسال فرم اولیه'
        return 'ارسال لینک فرم اولیه'


def intake_status(appointment):
    invitation = getattr(appointment, 'intake_invitation', None)
    if not invitation:
        return IntakeStatus.READY
    if invitation.completed_at:
        return IntakeStatus.COMPLETE
    if invitation.expires_at <= timezone.now():
        return IntakeStatus.EXPIRED
    if invitation.delivery_in_progress:
        return IntakeStatus.PENDING
    if invitation.started_at:
        return IntakeStatus.QR_STARTED if invitation.sms_status == 'qr_ready' else IntakeStatus.STARTED
    if invitation.sms_status in ('accepted', 'resending'):
        return IntakeStatus.SENT
    if invitation.sms_status == 'qr_ready':
        return IntakeStatus.QR_READY
    if invitation.sms_status == 'link_ready':
        return IntakeStatus.LINK_READY
    if invitation.sms_status == 'failed' or invitation.sent_at:
        return IntakeStatus.FAILED
    return IntakeStatus.READY


class IntakeInvitation(models.Model):
    appointment = models.OneToOneField('core.VisitAppointment', on_delete=models.CASCADE, related_name='intake_invitation')
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    sent_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    answers = models.JSONField(default=dict, blank=True)
    consent_version = models.CharField(max_length=20, blank=True)
    consent_at = models.DateTimeField(null=True, blank=True)
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    sms_status = models.CharField(max_length=20, default='pending')

    @property
    def delivery_in_progress(self):
        return (self.sms_status in ('pending', 'resending') and self.sent_at is not None
                and self.sent_at > timezone.now() - timedelta(minutes=2))

    class Meta:
        ordering = ['-id']
