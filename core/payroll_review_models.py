from django.db import models
from django.conf import settings

class PayrollReviewVersion(models.Model):
    """Append-only draft policy; never changes amounts or closes a payroll."""
    profile = models.ForeignKey('core.EmployeeProfile', null=True, blank=True,
                                  on_delete=models.PROTECT, related_name='payroll_review_versions')
    effective_month = models.DateField(db_index=True)
    values = models.JSONField(default=dict)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-effective_month', '-pk']
        indexes = [models.Index(fields=['profile','effective_month'],name='pay_review_profile_month')]

class PayrollBankAccount(models.Model):
    """Append-only account verification, never used to dispatch payment."""
    profile = models.ForeignKey('core.EmployeeProfile', on_delete=models.PROTECT, related_name='payroll_bank_accounts')
    bank = models.CharField(max_length=32, default='unknown')
    direct_account_cipher = models.TextField(blank=True,default='')
    direct_account_last4 = models.CharField(max_length=4,blank=True,default='')
    iban_cipher = models.TextField(blank=True,default='')
    last4 = models.CharField(max_length=4,blank=True,default='')
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    verified_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-pk']

class PayrollEvidenceReview(models.Model):
    """Append-only management-reviewed payroll facts; never a payment/clinical write."""
    profile=models.ForeignKey('core.EmployeeProfile',on_delete=models.PROTECT,related_name='payroll_evidence_reviews')
    event_date=models.DateField(db_index=True)
    kind=models.CharField(max_length=32)
    source_ref=models.CharField(max_length=100)
    decision=models.CharField(max_length=12,choices=[('approved','تأیید'),('void','لغو')])
    value=models.CharField(max_length=40,blank=True)
    note=models.CharField(max_length=500)
    reviewed_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    reviewed_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-pk']
        indexes=[models.Index(fields=['profile','event_date','kind'],name='pay_evidence_profile_date')]

class PayrollMissionDay(models.Model):
    """Actual completed day attached to an approved existing mission request.
    Never exposes compensation rates to claimants or branch managers.
    """
    request=models.ForeignKey('core.LeaveRequest',on_delete=models.PROTECT,related_name='completed_mission_days')
    profile=models.ForeignKey('core.EmployeeProfile',on_delete=models.PROTECT,related_name='completed_payroll_mission_days')
    branch=models.ForeignKey('core.Branch',on_delete=models.PROTECT)
    day=models.DateField(db_index=True)
    driving=models.BooleanField(default=False)
    destination=models.CharField(max_length=140)
    completion_note=models.CharField(max_length=500)
    status=models.CharField(max_length=12,choices=[('pending','در انتظار تأیید انجام'),('approved','انجام تأیید شد'),('rejected','رد شده'),('void','لغو شده')],default='pending')
    submitted_at=models.DateTimeField(auto_now_add=True)
    reviewed_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='reviewed_mission_days',null=True,blank=True)
    reviewed_at=models.DateTimeField(null=True,blank=True)
    review_note=models.CharField(max_length=500,blank=True)
    class Meta:
        ordering=['-day','-pk']
        constraints=[models.UniqueConstraint(fields=['profile','day'],name='uniq_payroll_mission_person_day')]


class PayrollParticipation(models.Model):
    """Append-only roster policy, separate from accounts, pay rules and closed snapshots."""
    profile=models.ForeignKey('core.EmployeeProfile',on_delete=models.PROTECT,related_name='payroll_participation_versions')
    effective_month=models.DateField(db_index=True)
    included=models.BooleanField(default=True)
    reason=models.CharField(max_length=500)
    created_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-effective_month','-pk']
        indexes=[models.Index(fields=['profile','effective_month'],name='pay_participant_month')]
