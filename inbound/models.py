from django.db import models


class Policy(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True)
    revision = models.PositiveIntegerField(default=0)
    rows = models.JSONField(default=list)
    owner_extensions = models.JSONField(default=list)
    closed = models.BooleanField(default=False)
    callbacks = models.BooleanField(default=False)
    editor_id = models.PositiveBigIntegerField(null=True)


class Callback(models.Model):
    call_id = models.UUIDField(primary_key=True)
    phone = models.CharField(max_length=11)
    created = models.DateTimeField(auto_now_add=True)
    lead_id = models.PositiveBigIntegerField(null=True)
    resolved = models.BooleanField(default=False)
