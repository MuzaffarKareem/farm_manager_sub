from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.farms.models import FarmOwned


class AuditEvent(FarmOwned):
    """Append-only: who, what, before, after, when (FR-U-18, NF10).

    UPDATE/DELETE are blocked by a trigger and by revoked grants for the app login.
    """

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    action = models.CharField(max_length=60)
    object_type = models.CharField(max_length=60, blank=True)
    object_id = models.CharField(max_length=40, blank=True)
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["farm", "-created_at"], name="audit_farm_created_idx")]
