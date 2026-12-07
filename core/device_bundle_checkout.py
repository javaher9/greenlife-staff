"""Server-side rules for one complimentary device session on immediate checkout."""
from decimal import Decimal

from .device_pricing import device_tariff_factor
from .models import DeviceTypeSchedule, FinancialTransaction

OFFER_KEY = "device_instant_offer"
OFFER_VERSION = 1
NORMAL = "normal"
INSTANT = "instant"
PROMOTIONAL_STATES = ("finalized", "payment_pending")
ACTIVE_REVIEWS = ("pending", "approved")


def normalized_device_label(value):
    return "".join(ch for ch in (value or "").casefold() if ch.isalnum())


def quote_device_identity(name):
    """Record an exact, unambiguous active device-bank identity; unknown stays unknown."""
    from django.db.models import Q
    title = (name or "").strip()
    if not title:
        return "", ""
    rows = list(DeviceTypeSchedule.objects.filter(is_active=True).filter(
        Q(name__iexact=title) | Q(code__iexact=title)
    ).values_list("code", "price_unit")[:2])
    return rows[0] if len(rows) == 1 else ("", "")


def visit_income(appointment_id):
    return FinancialTransaction.objects.filter(
        appointment_id=appointment_id, source="manual", entry_type="inc",
        review_status__in=ACTIVE_REVIEWS,
    )


def promo_receipt(entry):
    data = (entry.raw_data or {}).get(OFFER_KEY)
    return data if isinstance(data, dict) and data.get("version") == OFFER_VERSION else None


def pending_promo(appointment_id):
    return visit_income(appointment_id).filter(
        review_status="pending", raw_data__device_instant_offer__version=OFFER_VERSION,
    ).exists()


def _excluded(device):
    code = normalized_device_label(device.code)
    name = normalized_device_label(device.name)
    excluded_aliases = ("cryo", "kryo", "kerayo", "کرایو", "کریو", "کرایولیپولیز", "define", "دیفاین", "دیفین")
    return (
        code.startswith(("cryo", "kryo", "dif", "define"))
        or device_tariff_factor(device) == 2
        or any(alias in name or alias in code for alias in excluded_aliases)
    )


def checkout_offer(plan, *, exclude_receipt_pk=None):
    """Retain normal prices until finance approves the one exact receipt.

    Requires caller's visit row lock when storing or approving a receipt. Mixed
    lines are included in the full checkout total but never get other discounts.
    """
    if (
        not plan or plan.status not in PROMOTIONAL_STATES
        or plan.final_amount_toman <= 0 or plan.discount_toman
    ):
        return None
    prior = visit_income(plan.appointment_id)
    if exclude_receipt_pk is not None:
        prior = prior.exclude(pk=exclude_receipt_pk)
    if prior.exists():
        return None
    lines = list(plan.included_items.order_by("pk"))
    normal = sum((line.line_total_toman for line in lines), Decimal("0"))
    if normal != plan.final_amount_toman:
        return None
    codes = {line.device_schedule_code for line in lines if line.device_schedule_code}
    devices = DeviceTypeSchedule.objects.filter(code__in=codes, is_active=True).in_bulk(field_name="code")
    eligible = []
    for line in lines:
        device = devices.get(line.device_schedule_code)
        if (
            line.kind == "device" and line.quantity == 5 and line.units_per_session == 1
            and line.device_quote_unit == "session" and device and device.price_unit == "session"
            and not _excluded(device) and line.unit_price_toman > 0
            and line.unit_price_toman == line.catalog_tariff_toman
        ):
            eligible.append({"item_id": line.pk, "device_code": device.code,
                             "delivered_sessions": 5, "complimentary_sessions": 1,
                             "unit_price_toman": str(line.unit_price_toman)})
    discount = sum((Decimal(row["unit_price_toman"]) for row in eligible), Decimal("0"))
    if not discount or normal <= discount:
        return None
    return {
        "version": OFFER_VERSION, "plan_id": plan.pk,
        "normal_toman": str(normal), "discount_toman": str(discount),
        "checkout_toman": str(normal - discount), "eligible": eligible,
        "lines": [{"item_id": line.pk, "kind": line.kind, "device_code": line.device_schedule_code,
                   "quantity": line.quantity, "units_per_session": line.units_per_session,
                   "unit_price_toman": str(line.unit_price_toman),
                   "line_total_toman": str(line.line_total_toman)} for line in lines],
    }


def exact_offer_receipt(entry, plan, snapshot):
    if entry.review_status != "pending" or not plan:
        return False
    offer = checkout_offer(plan, exclude_receipt_pk=entry.pk)
    return bool(offer and offer == snapshot and entry.amount == Decimal(offer["checkout_toman"]) * 10)


def promo_amount_rial(snapshot):
    return Decimal(snapshot["checkout_toman"]) * 10
