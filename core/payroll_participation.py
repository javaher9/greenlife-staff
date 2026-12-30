from django.db.models import BooleanField, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce
from .payroll_review_models import PayrollParticipation


def participating_profiles(qs, month):
    """Unconfigured profiles retain existing behavior; latest effective version wins."""
    latest=PayrollParticipation.objects.filter(profile_id=OuterRef('pk'),effective_month__lte=month).order_by('-effective_month','-pk').values('included')[:1]
    return qs.annotate(payroll_included=Coalesce(Subquery(latest,output_field=BooleanField()),Value(True))).filter(payroll_included=True)


def participation_at(profile, month):
    return PayrollParticipation.objects.filter(profile=profile,effective_month__lte=month).first()
