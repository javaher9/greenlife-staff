from django.db import models


class InventoryLock(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True)
    digest = models.CharField(max_length=256, blank=True)
    failures = models.PositiveSmallIntegerField(default=0)
    blocked_until = models.DateTimeField(null=True)
