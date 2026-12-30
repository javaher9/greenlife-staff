"""Presentation-only currency formatting; canonical amounts are never modified."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from django import template

register = template.Library()

@register.filter
def payroll_amount(toman, unit="million"):
    if toman is None or toman == "":
        return "—"
    try:
        amount = Decimal(str(toman))
        if not amount.is_finite():
            return "—"
        with localcontext() as ctx:
            ctx.prec = max(40, len(amount.as_tuple().digits) + 10)
            if unit == "rial":
                value = amount * 10
            else:
                value = amount / 1_000_000
                # A nonzero real value must never look like a literal zero.
                if value and abs(value) < Decimal("0.01"):
                    return "−<0.01" if value < 0 else "<0.01"
                value = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if not value:
                return "0"
            s = format(value, ",f")
            return s.rstrip("0").rstrip(".") if "." in s else s
    except (InvalidOperation, ValueError, TypeError, ArithmeticError):
        return "—"
