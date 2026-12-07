"""Recorded Daya review outcomes, independent of sales or finance."""
from django.conf import settings
from django.db import models


class DayaVisitReview(models.Model):
    class Outcome(models.TextChoices):
        REVIEWED = 'reviewed', 'بررسی شد'
        DECLINED = 'declined', 'مراجع نخواست'
        NOT_APPLICABLE = 'not_applicable', 'مناسب نبود'

    appointment = models.OneToOneField(
        'core.VisitAppointment', on_delete=models.CASCADE, related_name='daya_review',
    )
    outcome = models.CharField(max_length=16, choices=Outcome.choices)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='daya_visit_reviews',
    )
    reviewed_at = models.DateTimeField(auto_now_add=True)
