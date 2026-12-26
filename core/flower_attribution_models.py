from django.conf import settings
from django.db import models


class FlowerAttributionDecision(models.Model):
    """One current decision per receipt; every transition also has an AuditLog."""
    STATUS = [('pending', 'در انتظار تأیید'), ('approved', 'تأیید مدیریت'),
              ('rejected', 'رد شده')]
    receipt = models.OneToOneField('core.FinancialTransaction', on_delete=models.CASCADE,
                                   related_name='flower_attribution_decision')
    flower = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                               related_name='flower_attribution_credits')
    phone = models.CharField(max_length=30)
    evidence = models.CharField(max_length=500)
    status = models.CharField(max_length=12, choices=STATUS, default='pending', db_index=True)
    receipt_snapshot = models.CharField(max_length=64)
    proposed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    related_name='flower_attribution_proposals')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    null=True, blank=True, related_name='flower_attribution_reviews')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
