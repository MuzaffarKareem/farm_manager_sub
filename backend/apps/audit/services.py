from __future__ import annotations

from typing import Any

from .models import AuditEvent


def record(
    actor: Any,
    action: str,
    object_type: str = "",
    object_id: object = "",
    before: Any = None,
    after: Any = None,
) -> AuditEvent:
    """Write one audit event in the current farm and transaction."""
    return AuditEvent.objects.create(
        actor=actor if getattr(actor, "pk", None) else None,
        action=action,
        object_type=object_type,
        object_id=str(object_id),
        before=before,
        after=after,
    )
