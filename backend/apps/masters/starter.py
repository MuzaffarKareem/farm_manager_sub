"""Starter data of the masters app: units, product groups, egg grades, Feed Bags, Walk-in."""

from __future__ import annotations

from .models import Customer, Item, ItemCategory, Unit

STARTER_UNITS: list[tuple[str, str, int | None]] = [
    ("box", "Box", 360),
    ("tray", "Tray", 30),
    ("egg", "Egg", 1),
    ("bag", "Bag", None),  # feed only
]
STARTER_EGG_GRADES = ["L1", "L4", "Starter", "Dirty", "Broken"]
FEED_ITEM = "Feed Bags"
WALK_IN = "Walk-in customer"


def apply_starter() -> None:
    """Add whatever is missing to the current farm. Idempotent."""
    for code, name, eggs in STARTER_UNITS:
        Unit.objects.get_or_create(code=code, defaults={"name": name, "eggs": eggs})
    eggs_cat, _ = ItemCategory.objects.get_or_create(name="Eggs")
    feed_cat, _ = ItemCategory.objects.get_or_create(name="Feed")
    for grade in STARTER_EGG_GRADES:
        Item.objects.get_or_create(
            name=grade, defaults={"category": eggs_cat, "kind": Item.Kind.EGG}
        )
    Item.objects.get_or_create(
        name=FEED_ITEM, defaults={"category": feed_cat, "kind": Item.Kind.FEED}
    )
    if not Customer.objects.filter(is_walk_in=True).exists():
        Customer.objects.create(name=WALK_IN, is_walk_in=True)
