import uuid
from django.db import models

class PhoneAssistantDispatch(models.Model):
    """Single-use, explicitly allowlisted voice-pilot handoff to a trusted worker."""
    STATES = [(x, x) for x in ("claimed", "started", "completed", "expired", "aborted")]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request_id = models.UUIDField(unique=True, editable=False)
    prospect = models.ForeignKey("core.PhoneAssistantProspect", on_delete=models.PROTECT, related_name="dispatches")
    assistant = models.SlugField(max_length=12)
    state = models.CharField(max_length=12, choices=STATES, default="claimed")
    expires_at = models.DateTimeField()
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    event = models.OneToOneField("core.PhoneAssistantCallEvent", on_delete=models.PROTECT, null=True, blank=True)
    outcome = models.CharField(max_length=16, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["prospect"], condition=models.Q(state__in=["claimed", "started"]), name="one_active_voice_dispatch_per_prospect"),
            models.UniqueConstraint(fields=["assistant"], condition=models.Q(state__in=["claimed", "started"]), name="one_active_voice_dispatch_per_assistant"),
        ]
