from django.conf import settings
from django.db import models


class VisitPreparation(models.Model):
    """Per-visit enrollment snapshot; absence means the legacy flow."""
    class Waiver(models.TextChoices):
        NOT_NEEDED = 'not_needed', 'اسکن از نظر پزشک لازم نیست'
        UNAVAILABLE = 'unavailable', 'اسکن در دسترس نیست'
        URGENT = 'urgent', 'رسیدگی فوری'

    appointment = models.OneToOneField(
        'core.VisitAppointment', on_delete=models.CASCADE, related_name='preparation',
    )
    canonical_patient = models.ForeignKey(
        'core.PatientProfile', on_delete=models.SET_NULL, null=True, related_name='+',
    )
    enrolled_at = models.DateTimeField()
    enrolled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+',
    )
    waiver_reason = models.CharField(max_length=20, choices=Waiver.choices, blank=True, default='')
    waived_at = models.DateTimeField(null=True, blank=True)
    waived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
