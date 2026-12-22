from django.db import models


class StartSlimmingIntake(models.Model):
    """Durable acquisition receipt; independent of editable follow-up notes."""
    lead = models.OneToOneField('core.ReferralLead', on_delete=models.CASCADE, related_name='start_slimming_intake')
    external_id = models.CharField(max_length=80, unique=True)
    branch = models.CharField(max_length=20, choices=[('niavaran', 'نیاوران'), ('pounak', 'پونک')], db_index=True)
    contact_consent = models.BooleanField()
    received_at = models.DateTimeField(auto_now_add=True)
    attribution = models.JSONField(default=dict)
