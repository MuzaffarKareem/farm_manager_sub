"""The guards of SRS 18.4, in one place. They read the subscription; they never write it.

``require_writable`` runs at the START of a write (FR-B2): a posting already running finishes.
"""

from __future__ import annotations

import datetime

from apps.farms.context import require_farm_id

from . import services as s

READ_ONLY_STATES = frozenset({s.SUSPENDED, s.CANCELLED})

SUSPENDED_MESSAGE = (
    "This farm's subscription is suspended, so it is read-only until payment is recorded. "
    "Nothing is lost; entries waiting for approval stay waiting. The Owner can see the "
    "Subscription page."
)
CANCELLED_MESSAGE = (
    "This farm's subscription is cancelled, so it is read-only. You can still view, print and "
    "export your data, or come back by paying."
)
NO_SUBSCRIPTION_MESSAGE = "This farm has no subscription, so it is read-only."


class NotWritable(Exception):
    """The farm's subscription does not allow changes right now."""


def read_only_reason(
    farm_id: int | None = None, now: datetime.datetime | None = None
) -> str | None:
    """Why this farm cannot be written to, or ``None`` when it can."""
    farm_id = farm_id if farm_id is not None else require_farm_id()
    state = s.current_state(farm_id, now)
    if state is None:
        return NO_SUBSCRIPTION_MESSAGE  # fails closed
    if state == s.SUSPENDED:
        return SUSPENDED_MESSAGE
    if state == s.CANCELLED:
        return CANCELLED_MESSAGE
    return None


def require_writable(farm_id: int | None = None) -> None:
    reason = read_only_reason(farm_id)
    if reason is not None:
        raise NotWritable(reason)


def may_sign_in(role: str, state: str | None) -> bool:
    """SRS 18.2: Suspended lets Owner and Admins in; Cancelled lets the Owner in."""
    if state is None or state in (s.TRIAL, s.ACTIVE, s.PAST_DUE):
        return state is not None
    if state == s.SUSPENDED:
        return role in ("owner", "admin")
    return role == "owner"


def sign_in_message(state: str | None) -> str:
    if state == s.CANCELLED:
        return "This farm's subscription is cancelled. Only the Owner can sign in."
    return "This farm's subscription is suspended. Only the Owner and Admins can sign in."
