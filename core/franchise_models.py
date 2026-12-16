"""Business development records are separate from patient leads and messaging."""
from django.db import models


class FranchiseProspect(models.Model):
    phone = models.CharField(max_length=11, unique=True)
    city = models.CharField(max_length=60)
    name = models.CharField(max_length=150)
    research = models.JSONField()
    stage = models.CharField(max_length=16, default='new')
    follow_up = models.DateField(null=True, blank=True)
    version = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['city', 'name'], name='franchise_unique_office')
        ]


class FranchiseEvent(models.Model):
    prospect = models.ForeignKey(FranchiseProspect, related_name='events', on_delete=models.CASCADE)
    actor = models.ForeignKey('auth.User', null=True, on_delete=models.SET_NULL)
    stage = models.CharField(max_length=16)
    note = models.CharField(max_length=1200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    follow_up = models.DateField(null=True, blank=True)
