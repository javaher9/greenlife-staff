from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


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
        return (self.sms_status == 'pending' and self.sent_at is not None
                and self.sent_at > timezone.now() - timedelta(minutes=2))

    class Meta:
        ordering = ['-id']
