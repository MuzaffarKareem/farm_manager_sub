from __future__ import annotations

from typing import Any

from .models import Membership


class NotMember(Exception):
    """The caller is not an active member of this farm."""


def require_member(actor: Any) -> None:
    """Owner or Admin of the current farm (M7 refines this into permission codes)."""
    if actor is None or not getattr(actor, "pk", None):
        raise NotMember("Sign in as a member of this farm")
    if not Membership.objects.filter(person=actor, is_active=True).exists():
        raise NotMember("Sign in as a member of this farm")
