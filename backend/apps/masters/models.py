from __future__ import annotations

from django.db import models

from apps.farms.models import FarmOwned


class Unit(FarmOwned):
    """Fixed units, the same for every farm; users never add or resize them (FR-U1).

    1 Box = 12 Trays = 360 Eggs. ``eggs`` is None for Bag (feed only).
    """

    code = models.CharField(max_length=10)
    name = models.CharField(max_length=30)
    eggs = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "code"], name="masters_unit_farm_code_uniq")
        ]


class ItemCategory(FarmOwned):
    """A product group: "Eggs" or "Feed". Deactivated, never deleted (FR-I3)."""

    name = models.CharField(max_length=60)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "name"], name="masters_category_farm_name_uniq")
        ]


class Item(FarmOwned):
    """What an invoice line sells: an egg grade (L1, L4, ...) or Feed Bags."""

    class Kind(models.TextChoices):
        EGG = "egg", "Egg grade"
        FEED = "feed", "Feed (whole Bags)"

    name = models.CharField(max_length=60)
    category = models.ForeignKey(ItemCategory, on_delete=models.PROTECT, related_name="items")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    # Only pre-fills a new invoice line (FR-I1); never used to compute anything.
    default_box_rate = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "name"], name="masters_item_farm_name_uniq"),
            models.CheckConstraint(
                condition=models.Q(kind="egg") | models.Q(default_box_rate__isnull=True),
                name="masters_item_box_rate_eggs_only",
            ),
        ]


class Customer(FarmOwned):
    """Names are NOT unique (a duplicate only warns). One Walk-in per farm (FR-C2)."""

    name = models.CharField(max_length=150)
    phone = models.CharField(max_length=40, blank=True)
    address = models.CharField(max_length=255, blank=True)
    notes = models.TextField(blank=True)
    credit_limit = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    is_active = models.BooleanField(default=True)
    is_walk_in = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm"],
                condition=models.Q(is_walk_in=True),
                name="masters_customer_single_walk_in",
            ),
            models.CheckConstraint(
                condition=models.Q(is_walk_in=False) | models.Q(is_active=True),
                name="masters_walk_in_always_active",
            ),
            models.CheckConstraint(
                condition=models.Q(credit_limit__isnull=True) | models.Q(credit_limit__gte=0),
                name="masters_customer_limit_not_negative",
            ),
        ]
        indexes = [models.Index(fields=["farm", "name"], name="masters_customer_farm_name_idx")]
