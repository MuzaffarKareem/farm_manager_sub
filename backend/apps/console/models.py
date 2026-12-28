"""Platform tables of the operator's console (SRS 19.1). None holds a farm's business data."""

from __future__ import annotations

from django.conf import settings
from django.db import models


class Announcement(models.Model):
    """A line shown to all farms or to one (M9f shows it). Ended, never edited."""

    text = models.CharField(max_length=300)
    farm = models.ForeignKey(
        "farms.Farm", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.text[:40]


class PlatformSignInFailure(models.Model):
    """A refused operator sign-in, for the short lock (same rule as a farm: SRS 17)."""

    login_name = models.CharField(max_length=64, blank=True)
    address = models.CharField(max_length=45, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["login_name", "-at"], name="opfail_name_idx"),
            models.Index(fields=["address", "-at"], name="opfail_addr_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.login_name} from {self.address}"


class ServerError(models.Model):
    """One row per server error (5xx): time, route and status only, never a request body. It
    feeds the console's health count until monitoring arrives (M10)."""

    at = models.DateTimeField(auto_now_add=True)
    route = models.CharField(max_length=120)
    status = models.PositiveSmallIntegerField()

    class Meta:
        indexes = [models.Index(fields=["-at"], name="servererror_at_idx")]

    def __str__(self) -> str:
        return f"{self.status} {self.route}"


class DomainRequest(models.Model):
    """An Owner's request to use their own domain (plans with ``own_domain``). The operator checks
    the DNS and approves; approval adds the farm's second address. Platform table with a farm
    column and no row-level security (explicit entry in ``PLATFORM_TABLES_WITH_FARM_ID``)."""

    PENDING, APPROVED, REJECTED = "pending", "approved", "rejected"
    farm = models.ForeignKey("farms.Farm", on_delete=models.PROTECT, related_name="+")
    host = models.CharField(max_length=253)
    status = models.CharField(max_length=10, default=PENDING)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm"], condition=models.Q(status="pending"), name="one_pending_domain"
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["pending", "approved", "rejected"]),
                name="domainrequest_status_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.host} ({self.status})"


class BackupRun(models.Model):
    """One backup the operator's script says it made (``manage.py record_backup``). The app cannot
    see the file; this row is what the health page shows as "last backup"."""

    at = models.DateTimeField(auto_now_add=True)
    size_bytes = models.BigIntegerField(default=0)
    checksum = models.CharField(max_length=64, blank=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        indexes = [models.Index(fields=["-at"], name="backuprun_at_idx")]

    def __str__(self) -> str:
        return f"backup {self.at:%Y-%m-%d %H:%M}"
