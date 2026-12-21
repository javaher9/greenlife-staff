from django.conf import settings
from django.db import models


class PrivateCallCenterEvent(models.Model):
    title = models.CharField(max_length=100)
    slug = models.SlugField(unique=True)
    editors = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="private_call_center_events", blank=True)
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.title


class PrivateCallCenterGuest(models.Model):
    event = models.ForeignKey(PrivateCallCenterEvent, on_delete=models.CASCADE, related_name="guests")
    roster_key = models.CharField(max_length=50)
    position = models.PositiveIntegerField()
    name = models.CharField(max_length=150)
    phone = models.CharField(max_length=24, blank=True)
    introducer = models.CharField(max_length=80, blank=True)
    confirmed = models.BooleanField(default=False)
    present = models.BooleanField(default=False)
    companions = models.PositiveSmallIntegerField(default=0)
    note = models.CharField(max_length=350, blank=True)
    revision = models.PositiveIntegerField(default=0)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "id")
        constraints = [models.UniqueConstraint(fields=("event", "roster_key"), name="private_event_unique_roster_key")]
