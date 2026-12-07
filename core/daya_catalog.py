"""Stable service identity for the all-branch Daya session tariff."""
from .models import TreatmentCatalogItem


DAYA_KIND = "daya_package"
DAYA_TITLE = "پکیج دایا"
DAYA_UNIT = "جلسه"


def daya_complimentary_sessions(quantity):
    """Exactly five Daya sessions include one free session; no bundle stacking."""
    return 1 if quantity == 5 else 0


def daya_tariff():
    return TreatmentCatalogItem.objects.filter(
        category=DAYA_KIND, name=DAYA_TITLE, branch__isnull=True,
        unit_label=DAYA_UNIT, is_active=True, price_toman__gt=0,
    ).order_by("id").first()
