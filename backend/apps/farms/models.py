from __future__ import annotations

from typing import Any

from django.db import models

from .context import NoFarmSet, get_farm_id, require_farm_id


class Farm(models.Model):
    """A tenant. Platform table: no farm column, no row-level security."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        SUSPENDED = "suspended", "Suspended"
        CANCELLED = "cancelled", "Cancelled"

    name = models.CharField(max_length=200)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    time_zone = models.CharField(max_length=64, default="UTC")
    currency_label = models.CharField(max_length=10, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.name


class FarmDomain(models.Model):
    """The address of a farm. Platform table, readable before any farm is set (FR-T7)."""

    farm = models.ForeignKey(Farm, on_delete=models.PROTECT, related_name="domains")
    host = models.CharField(max_length=253, unique=True)

    def __str__(self) -> str:
        return self.host

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.host = self.host.lower()
        super().save(*args, **kwargs)


class ScopedManager(models.Manager[Any]):
    """Returns only the current farm's rows. With no farm set it RAISES (FR-T4)."""

    use_in_migrations = False

    def get_queryset(self) -> models.QuerySet[Any]:
        return super().get_queryset().filter(farm_id=require_farm_id())


class FarmOwned(models.Model):
    """Base for every table of farm business data (FR-T1)."""

    farm = models.ForeignKey(Farm, on_delete=models.PROTECT, related_name="+", editable=False)

    objects = ScopedManager()
    # Unfiltered. Platform code, farm provisioning and tests only (a test enforces this).
    all_farms: models.Manager[Any] = models.Manager()

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        current = get_farm_id()
        if self.farm_id is None:
            if current is None:
                raise NoFarmSet(f"Cannot save {type(self).__name__} with no farm set")
            self.farm_id = current
        elif current is not None and self.farm_id != current:
            raise NoFarmSet(f"{type(self).__name__} belongs to another farm than the current one")
        super().save(*args, **kwargs)


class FarmProfile(FarmOwned):
    """What a farm prints on its documents. Logo and palettes arrive in M9."""

    address = models.CharField(max_length=255, blank=True)
    phone = models.CharField(max_length=40, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["farm"], name="farms_profile_one_per_farm")]

    def __str__(self) -> str:
        return f"Profile of farm {self.farm_id}"
