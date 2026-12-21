"""Non-visit clinical sales proposals; never fabricate a doctor's appointment."""
from django.conf import settings
from django.db import models
from django.utils import timezone


class IndependentTreatmentRequest(models.Model):
    STATUS = [
        ('draft', 'پیش‌نویس مشاور'),
        ('pending_review', 'منتظر بررسی پزشک'),
        ('approved', 'تأیید پزشکی'),
        ('rejected', 'برگشت به مشاور'),
        ('scheduled', 'نوبت واقعی ثبت شده'),
    ]
    patient = models.ForeignKey('core.PatientProfile', on_delete=models.PROTECT,
                                related_name='independent_treatment_requests')
    branch = models.ForeignKey('core.Branch', on_delete=models.PROTECT,
                               related_name='independent_treatment_requests')
    consultant = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                   related_name='independent_treatment_requests')
    # A previous real call-center owner survives this independent clinical path.
    # This is explicitly NOT the consultant or the person collecting payment.
    attributed_lead = models.ForeignKey(
        'core.ReferralLead', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='independent_treatment_requests')
    call_center_owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='independent_attributed_treatments')
    status = models.CharField(max_length=20, choices=STATUS, default='draft', db_index=True)
    consultant_note = models.TextField(blank=True, max_length=2000)
    medical_note = models.TextField(blank=True, max_length=2500)
    medical_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='reviewed_independent_treatments')
    medical_reviewed_at = models.DateTimeField(null=True, blank=True)
    actual_appointment = models.OneToOneField(
        'core.VisitAppointment', null=True, blank=True, on_delete=models.PROTECT,
        related_name='independent_treatment_request')
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [models.Index(fields=['branch', 'status', '-created_at'],
                                name='indtr_branch_status_date')]

    @property
    def total_toman(self):
        return sum((item.line_total_toman for item in self.items.all()), 0)


class IndependentTreatmentItem(models.Model):
    KIND = [('device', 'دستگاه'), ('lipolytic', 'لیپولیتیک')]
    request = models.ForeignKey('core.IndependentTreatmentRequest',
                                on_delete=models.CASCADE, related_name='items')
    kind = models.CharField(max_length=15, choices=KIND)
    title = models.CharField(max_length=180)
    area = models.CharField(max_length=140, blank=True)
    quantity = models.PositiveSmallIntegerField(default=1)
    units_per_session = models.PositiveSmallIntegerField(default=1)
    unit_price_toman = models.DecimalField(max_digits=18, decimal_places=0)
    note = models.TextField(blank=True, max_length=2000)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['id']

    @property
    def line_total_toman(self):
        return self.unit_price_toman * self.quantity * self.units_per_session
