from __future__ import annotations

from typing import Any

from django.db import models

from . import hosts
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
        hosts.forget()

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        result = super().delete(*args, **kwargs)
        hosts.forget()
        return result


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
    """What a farm prints on its documents and how its screens look (SRS 19.3)."""

    address = models.CharField(max_length=255, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    # Empty means "use the farm's name". The Owner may print a different trading name.
    display_name = models.CharField(max_length=120, blank=True)
    # One of apps.farms.branding.PALETTES; never a free colour (FR-BR1).
    palette = models.CharField(max_length=20, default="green")
    # PNG or JPEG, at most 200 KB, kept in the database so a backup holds it (D-decision M9).
    logo = models.BinaryField(null=True, blank=True)
    logo_type = models.CharField(max_length=10, blank=True)
    logo_version = models.PositiveIntegerField(default=0)
    # Go-live checklist steps the Owner marked "not needed here" (FR-O3): keys such as "partners".
    golive_skipped = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["farm"], name="farms_profile_one_per_farm")]

    def __str__(self) -> str:
        return f"Profile of farm {self.farm_id}"
