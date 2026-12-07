"""Internal consultant reminder preferences and privacy-minimized audit."""
from django.conf import settings
from django.db import models


class ClinicFollowupReminderPreference(models.Model):
    consultant = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="clinic_followup_reminder_preference",
    )
    opted_out = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)


class ClinicFollowupReminderEvent(models.Model):
    PHASES = (("due", "امروز"), ("overdue", "عقب‌افتاده"))

    # Keep a reference ID for audit without protecting or changing visit retention.
    source_visit_id = models.PositiveBigIntegerField()
    due_on = models.DateField()
    phase = models.CharField(max_length=8, choices=PHASES)
    consultant = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
        related_name="clinic_followup_reminder_events",
    )
    notification = models.ForeignKey(
        "core.StaffNotification", null=True, on_delete=models.SET_NULL,
        related_name="clinic_followup_events",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=("source_visit_id", "due_on", "phase"), name="clinic_followup_visit_due_phase_uniq",
        )]
