"""What a farm's screens show from the operator's announcements (plain text, one line each)."""

from __future__ import annotations

from typing import Any

from django.db.models import Q
from django.utils import timezone

from .models import Announcement


def live_for(farm_id: int) -> list[dict[str, Any]]:
    now = timezone.now()
    rows = Announcement.objects.filter(
        Q(farm__isnull=True) | Q(farm_id=farm_id),
        starts_at__lte=now,
        ended_at__isnull=True,
    ).filter(Q(ends_at__isnull=True) | Q(ends_at__gt=now))
    return [{"id": a.pk, "text": a.text} for a in rows.order_by("-id")[:5]]
