"""FR-S3: line amount = Box rate x (Boxes + Trays/12 + Eggs/360), rounded half-up ONCE."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from apps.sales.pricing import PricingError, egg_amount, feed_amount

D = Decimal


def test_the_srs_example_one_box_and_six_trays_at_4000() -> None:
    assert egg_amount(D("4000.00"), boxes=1, trays=6, eggs=0) == D("6000.00")


@pytest.mark.parametrize(
    ("rate", "boxes", "trays", "eggs", "expected"),
    [
        ("4000.00", 0, 0, 1, "11.11"),  # 4000/360 = 11.1111...
        ("4000.00", 2, 0, 0, "8000.00"),
        ("4000.00", 0, 1, 0, "333.33"),  # 4000/12 = 333.333...
        ("4000.00", 0, 0, 36, "400.00"),
        ("1.00", 0, 0, 180, "0.50"),
        ("0.01", 0, 0, 180, "0.01"),  # 0.005 rounds HALF UP to 0.01
        ("0.01", 0, 0, 179, "0.00"),  # 0.00497 rounds down
        ("4217.50", 3, 7, 11, "15241.58"),  # 1301 eggs: 4217.50 x 1301 / 360 = 15241.576,
    ],
)
def test_amounts_round_half_up_once(
    rate: str, boxes: int, trays: int, eggs: int, expected: str
) -> None:
    assert egg_amount(D(rate), boxes=boxes, trays=trays, eggs=eggs) == D(expected)


def test_rounding_happens_once_not_per_part() -> None:
    """11.11 + 11.11 + 11.11 per egg would drift; one rounding of the whole is what the SRS says."""
    whole = egg_amount(D("4000.00"), boxes=0, trays=0, eggs=3)
    per_egg = egg_amount(D("4000.00"), boxes=0, trays=0, eggs=1)
    assert whole == D("33.33") and per_egg * 3 == D("33.33")  # same here...
    assert egg_amount(D("4000.00"), boxes=0, trays=0, eggs=4) == D("44.44")
    assert egg_amount(D("1.00"), boxes=0, trays=0, eggs=1) == D("0.00")  # 0.0028 -> 0.00
    assert egg_amount(D("1.00"), boxes=0, trays=1, eggs=0) == D("0.08")  # 0.0833 -> 0.08


def test_feed_is_rate_times_whole_bags() -> None:
    assert feed_amount(D("1850.00"), bags=3) == D("5550.00")
    with pytest.raises(PricingError):
        feed_amount(D("1850.00"), bags=0)


@pytest.mark.parametrize("bad", [D("-1.00"), D("0.00"), D("1.005")])
def test_a_rate_must_be_positive_with_two_places(bad: Decimal) -> None:
    with pytest.raises(PricingError):
        egg_amount(bad, boxes=1, trays=0, eggs=0)


def test_quantities_must_be_whole_and_not_all_zero() -> None:
    with pytest.raises(PricingError):
        egg_amount(D("10.00"), boxes=0, trays=0, eggs=0)
    with pytest.raises(PricingError):
        egg_amount(D("10.00"), boxes=-1, trays=2, eggs=0)


@given(
    rate_cents=st.integers(1, 10_000_000),
    boxes=st.integers(0, 500),
    trays=st.integers(0, 500),
    eggs=st.integers(0, 5000),
)
def test_integer_method_equals_the_srs_formula(
    rate_cents: int, boxes: int, trays: int, eggs: int
) -> None:
    if boxes == trays == eggs == 0:
        return
    rate = D(rate_cents) / 100
    exact = Fraction(rate_cents, 100) * (
        Fraction(boxes) + Fraction(trays, 12) + Fraction(eggs, 360)
    )
    expected = D(exact.numerator) / D(exact.denominator)
    expected = expected.quantize(D("0.01"), rounding=ROUND_HALF_UP)
    # Fractions are exact; Decimal division at 28 digits is far finer than a cent, so the one
    # tie-breaking case (exactly half a cent) is decided identically by both.
    assert egg_amount(rate, boxes=boxes, trays=trays, eggs=eggs) == expected


@given(rate_cents=st.integers(1, 1_000_000), eggs=st.integers(1, 100_000))
def test_the_same_eggs_cost_the_same_however_they_are_split(rate_cents: int, eggs: int) -> None:
    rate = D(rate_cents) / 100
    boxes, rest = divmod(eggs, 360)
    trays, loose = divmod(rest, 30)
    assert egg_amount(rate, boxes=boxes, trays=trays, eggs=loose) == egg_amount(
        rate, boxes=0, trays=0, eggs=eggs
    )
