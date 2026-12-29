"""One private feedback fact per completed device booking. No payroll mutation."""
from django.db import models
from django.contrib.auth.models import User


class DeviceSessionSurvey(models.Model):
    booking=models.OneToOneField('core.DeviceSessionBooking',on_delete=models.PROTECT,related_name='completion_survey')
    member=models.ForeignKey('core.CustomerPortalMember',on_delete=models.PROTECT,null=True,blank=True,related_name='device_completion_surveys')
    owner_phone=models.CharField(max_length=11,db_index=True,editable=False)
    operator=models.ForeignKey(User,on_delete=models.PROTECT,related_name='device_completion_surveys')
    branch=models.ForeignKey('core.Branch',on_delete=models.PROTECT,related_name='device_completion_surveys')
    completed_at=models.DateTimeField()
    score=models.PositiveSmallIntegerField(null=True,blank=True)
    submitted_at=models.DateTimeField(null=True,blank=True)
    voided_at=models.DateTimeField(null=True,blank=True)
    void_reason=models.CharField(max_length=32,blank=True)

    class Meta:
        ordering=['-completed_at','-pk']
        constraints=[
            models.CheckConstraint(condition=models.Q(score__isnull=True)|models.Q(score__gte=1,score__lte=5),name='device_survey_score_range'),
            models.CheckConstraint(condition=models.Q(score__isnull=True,submitted_at__isnull=True)|models.Q(score__isnull=False,submitted_at__isnull=False),name='device_survey_submission_pair'),
        ]
