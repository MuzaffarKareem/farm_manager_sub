from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.farms.models import FarmOwned


class DocumentSequence(FarmOwned):
    """Daily gap-free counter per (farm, document type, day) (rule 15, FR-T14)."""

    doc_type = models.CharField(max_length=5)
    day = models.DateField()
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "doc_type", "day"], name="core_docseq_farm_type_day_uniq"
            )
        ]


class IdempotencyKey(FarmOwned):
    """Makes retries of POSTs safe. Unique per (farm, user, key) (FR-T14, rule 7)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    key = models.CharField(max_length=100)
    request_hash = models.CharField(max_length=64)
    response_status = models.PositiveSmallIntegerField(null=True)
    response_body = models.JSONField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "user", "key"], name="core_idem_farm_user_key_uniq"
            )
        ]
