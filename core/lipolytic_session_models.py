from django.conf import settings
from django.db import models


class LipolyticPerformedSession(models.Model):
    """Actual encounter fact, not a prescription, vial count or payment."""
    STATUS = [('proposed','در انتظار تأیید پزشک'), ('confirmed','انجام تأیید شد'),
              ('rejected','رد شده توسط پزشک'), ('cancelled','لغو شده')]
    REVIEW = [('pending','در انتظار بررسی حقوق'), ('approved','نامزد تأییدشده حقوق'),
              ('rejected','خارج از محاسبه حقوق')]
    appointment = models.OneToOneField('core.VisitAppointment', on_delete=models.PROTECT,
                                       related_name='lipolytic_performed_session')
    program = models.ForeignKey('core.PatientLipolyticProgram', on_delete=models.PROTECT,
                                related_name='performed_sessions')
    patient = models.ForeignKey('core.PatientProfile', on_delete=models.PROTECT,
                                related_name='lipolytic_performed_sessions')
    branch = models.ForeignKey('core.Branch', on_delete=models.PROTECT)
    performer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                  related_name='lipolytic_performed_sessions')
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    related_name='lipolytic_recorded_sessions')
    protocol_snapshot = models.CharField(max_length=160)
    area_snapshot = models.CharField(max_length=120, blank=True)
    performed_on = models.DateField()
    status = models.CharField(max_length=12, choices=STATUS, default='proposed', db_index=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    review_status = models.CharField(max_length=12, choices=REVIEW, default='pending')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    null=True, blank=True, related_name='lipolytic_reviewed_sessions')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    candidate_rate_toman = models.PositiveIntegerField(default=0)
    recorded_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-performed_on', '-pk']
