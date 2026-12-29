from django.db import models
from django.conf import settings

class DoctorAttributionDecision(models.Model):
    """Independent reviewed attribution; never edits a receipt or payroll."""
    receipt=models.OneToOneField('core.FinancialTransaction',on_delete=models.CASCADE,related_name='doctor_attribution_decision')
    doctor=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='doctor_attribution_receipts')
    own_patient=models.BooleanField(default=False)
    status=models.CharField(max_length=12,choices=[('pending','پیشنهاد مشاور'),('approved','تأیید مدیریت'),('rejected','رد شده')],default='pending',db_index=True)
    evidence=models.CharField(max_length=500)
    receipt_snapshot=models.CharField(max_length=64)
    proposed_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='doctor_attribution_proposals')
    reviewed_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,null=True,blank=True,related_name='doctor_attribution_reviews')
    reviewed_at=models.DateTimeField(null=True,blank=True)
    updated_at=models.DateTimeField(auto_now=True)
