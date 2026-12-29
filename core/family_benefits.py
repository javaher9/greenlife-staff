from datetime import date
from decimal import Decimal
from .family_benefits_models import EmployeeFamilyBenefit, FamilyBenefitRate
START=date(2026,12,22)
ZERO=Decimal('0')
PERSONNEL=('employee','call_center','consultant','doctor','receptionist','quality_control')

def profile_scope(user, qs, country_scope=None):
    """Scope sensitive payroll/personnel family fields; no self approval."""
    from django.conf import settings
    p=getattr(user,'profile',None)
    if not user.is_active:return qs.none()
    privileged=user.is_superuser or (p and p.is_active and p.role=='admin') or (getattr(user,'username','').lower() in settings.EXECUTIVE_USERNAMES)
    if not privileged:
        if not p or not p.is_active:return qs.none()
        if p.role=='manager' and p.branch_id:qs=qs.filter(branch_id=p.branch_id)
        elif p.role=='internal_manager':qs=qs.filter(role__in=PERSONNEL)
        else:return qs.none()
    if country_scope:
        qs=qs.filter(country=country_scope)
    return qs

def _account_active(user):
    if not user or not user.is_authenticated or not user.is_active:return False
    p=getattr(user,'profile',None)
    return not p or p.is_active

def can_manage_global(user):
    from django.conf import settings
    return bool(_account_active(user) and user.username.lower() in settings.PAYROLL_OWNER_USERNAMES|settings.PAYROLL_MANAGE_USERNAMES)

def can_view_payroll(user):
    from django.conf import settings
    return bool(_account_active(user) and (can_manage_global(user) or user.username.lower() in settings.PAYROLL_VIEW_USERNAMES))

def can_export_bank_instruction(user):
    from django.conf import settings
    return bool(can_manage_global(user) and user.username.lower() in getattr(settings,'PAYROLL_BANK_EXPORT_USERNAMES',set()))


def can_finalize_payroll(user):
    from django.conf import settings
    return bool(can_manage_global(user) and user.username.lower() in getattr(settings,'PAYROLL_FINALIZE_USERNAMES',set()))


def family_allowance(profile,month,adjustment=None):
    # Unknown is distinct from confirmed zero, no eligibility inferred from marital status.
    if month<START:return dict(marriage=ZERO,child=ZERO,total=ZERO,needs_review=False,status='not_applicable',children=None)
    country=getattr(profile.country,'code',None)
    if country and country!='IR':return dict(marriage=ZERO,child=ZERO,total=ZERO,needs_review=False,status='other_country',children=None)
    if profile.role in ('scan_station','referrer'):return dict(marriage=ZERO,child=ZERO,total=ZERO,needs_review=False,status='not_applicable',children=None)
    fact=EmployeeFamilyBenefit.objects.filter(profile=profile,effective_month__lte=month).first()
    rate=FamilyBenefitRate.objects.filter(effective_month__lte=month).first()
    marital=None;child=None
    if country=='IR' and fact and rate and rate.approved_by_id and fact.separate_from_base:
        if fact.marriage_eligible is False:marital=ZERO
        elif fact.marriage_eligible is True and fact.marital_status=='married':marital=Decimal(rate.marriage_rial)/10
        if fact.eligible_children is not None:child=Decimal(rate.child_rial)*fact.eligible_children/10
        if adjustment and adjustment.bonus_toman and not adjustment.family_benefits_excluded_from_bonus:
            # Previously unstructured bonus may contain existing family allowances.
            if marital is not None and marital>0:marital=None
            if child is not None and child>0:child=None
    known=(marital or ZERO)+(child or ZERO)
    review=marital is None or child is None
    return dict(marriage=marital,child=child,total=known,needs_review=review,status='needs_review' if review else 'verified',children=fact.eligible_children if fact else None,marital_status=fact.marital_status if fact else 'unknown',fact_id=fact.pk if fact else None,rate_id=rate.pk if rate else None)
