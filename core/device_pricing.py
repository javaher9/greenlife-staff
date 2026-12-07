"""Calculate device tariffs from one base without rewriting plan snapshots."""
from decimal import Decimal, InvalidOperation
from .models import DeviceBaseTariff, DeviceTypeSchedule

MILLION = Decimal("1000000")


def to_toman_from_million(raw):
    value = str(raw if raw is not None else "").strip().replace(",", "")
    if not value:
        return None
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ValueError("مبلغ معتبر نیست.")
    if not amount.is_finite() or amount < 0 or amount > Decimal("999999999"):
        raise ValueError("مبلغ باید عددی غیرمنفی باشد.")
    if amount != amount.quantize(Decimal("0.001")):
        raise ValueError("مبلغ باید حداکثر سه رقم اعشار داشته باشد.")
    toman = amount * MILLION
    if toman != toman.to_integral_value():
        raise ValueError("مبلغ باید حداکثر سه رقم اعشار داشته باشد.")
    return toman


def from_toman_to_million(raw):
    if raw is None:
        return ""
    value = format(Decimal(raw) / MILLION, "f")
    return value.rstrip("0").rstrip(".") if "." in value else value


DEFINE_CODE = "dif70"
DEFINE_NAMES = frozenset({"define", "doubledefine", "دیفاین", "دابلدیفاین", "دبلدیفاین"})


def device_tariff_factor(device):
    """Return the approved multiplier for a bank row or saved device name."""
    code = getattr(device, "code", "").strip().casefold()
    name = getattr(device, "name", device) or ""
    # Match only exact canonical names after removing ordinary separators.
    name = "".join(ch for ch in name.casefold() if ch.isalnum())
    return 2 if code == DEFINE_CODE or name in DEFINE_NAMES or name == DEFINE_CODE else 1


def device_price_unit(device):
    return "cup" if device_tariff_factor(device) == 2 else device.price_unit


def device_unit_price(name, branch=None, *, base_price=None):
    """Use the shared base across branches; only DEFINE is twice the base.

    The branch positional argument remains compatible with old quote callers.
    Stored catalog overrides and existing package prices are never rewritten.
    """
    device = name
    if isinstance(name, str) and device_tariff_factor(name) == 1:
        device = DeviceTypeSchedule.objects.filter(name__iexact=name.strip()).order_by("id").first() or name
    if base_price is None:
        base_price = DeviceBaseTariff.current()
    return base_price * device_tariff_factor(device)


def apply_effective_device_tariff(device, base_price):
    """Expose computed display fields without mutating the model's stored tariff."""
    device.tariff_factor = device_tariff_factor(device)
    device.effective_price_unit = device_price_unit(device)
    device.effective_price_unit_display = dict(DeviceTypeSchedule.PRICE_UNITS).get(device.effective_price_unit, "")
    device.price_million = from_toman_to_million(device_unit_price(device, base_price=base_price))
