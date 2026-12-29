from django.db import models
from django.conf import settings
from django.core.validators import MaxValueValidator

class EmployeeFamilyBenefit(models.Model):
    """Effective-month profile facts; append-only via the restricted personnel form."""
    MARITAL=[('unknown','نامعلوم'),('single','مجرد'),('married','متأهل'),('other','سایر')]
    profile=models.ForeignKey('core.EmployeeProfile',on_delete=models.CASCADE,related_name='family_benefit_versions')
    effective_month=models.DateField()
    marital_status=models.CharField(max_length=12,choices=MARITAL,default='unknown')
    marriage_eligible=models.BooleanField(null=True,blank=True)
    eligible_children=models.PositiveSmallIntegerField(null=True,blank=True,validators=[MaxValueValidator(30)])
    separate_from_base=models.BooleanField(default=False)
    verified_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='verified_family_benefits')
    verified_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-effective_month','-pk']
        indexes=[models.Index(fields=['profile','effective_month'],name='family_profile_month_idx')]

class FamilyBenefitRate(models.Model):
    effective_month=models.DateField(unique=True)
    marriage_rial=models.DecimalField(max_digits=18,decimal_places=0)
    child_rial=models.DecimalField(max_digits=18,decimal_places=0)
    approved_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,null=True,blank=True,related_name='approved_family_rates')
    note=models.CharField(max_length=250)
    class Meta:
        ordering=['-effective_month']
