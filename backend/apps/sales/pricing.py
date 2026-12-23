"""Line amounts (FR-S3). Integer arithmetic, rounded half-up once, at the end."""

from __future__ import annotations

from decimal import Decimal

EGGS_PER_TRAY = 30
EGGS_PER_BOX = 360  # 12 trays x 30 eggs


class PricingError(ValueError):
    pass


def _rate_cents(rate: Decimal, what: str) -> int:
    if not isinstance(rate, Decimal) or rate <= 0 or rate != rate.quantize(Decimal("0.01")):
        raise PricingError(f"{what} must be a positive amount with at most 2 decimals")
    return int(rate * 100)


def _cents_to_decimal(cents: int) -> Decimal:
    return Decimal(cents).scaleb(-2).quantize(Decimal("0.01"))


def egg_amount(box_rate: Decimal, *, boxes: int, trays: int, eggs: int) -> Decimal:
    """Box rate x (Boxes + Trays/12 + Eggs/360), half-up to 2 places, rounded once."""
    if min(boxes, trays, eggs) < 0:
        raise PricingError("Quantities cannot be negative")
    total_eggs = boxes * EGGS_PER_BOX + trays * EGGS_PER_TRAY + eggs
    if total_eggs == 0:
        raise PricingError("Enter at least one Box, Tray or Egg")
    rate = _rate_cents(box_rate, "Box rate")
    # cents = rate * total_eggs / 360, half-up: (2n + d) // 2d for non-negative n
    cents = (2 * rate * total_eggs + EGGS_PER_BOX) // (2 * EGGS_PER_BOX)
    return _cents_to_decimal(cents)


def feed_amount(rate: Decimal, *, bags: int) -> Decimal:
    """Feed Bags: rate per Bag x whole Bags."""
    if bags < 1:
        raise PricingError("Enter at least one Bag")
    return _cents_to_decimal(_rate_cents(rate, "Rate") * bags)
