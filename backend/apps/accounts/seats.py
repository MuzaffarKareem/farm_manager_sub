"""People limits (SRS 18.1, FR-B1: people and features are counted, never records).

Seats used = active memberships (the Owner included) + invitations still waiting, because a
waiting invitation holds a seat. Counted inside the farm's own transaction, so the platform
never reads farm tables; the platform's ``FarmUsage.people`` is kept equal to the members."""

from __future__ import annotations

from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from apps.accounts.models import Invitation, Membership
from apps.farms.context import require_farm_id
from apps.subscriptions.models import FarmUsage, Subscription


def open_invitations() -> QuerySet[Invitation]:
    return Invitation.objects.filter(
        used_at__isnull=True, revoked_at__isnull=True, expires_at__gt=timezone.now()
    )


def seats_used(*, exclude_invitation: int | None = None) -> int:
    held = open_invitations()
    if exclude_invitation is not None:
        held = held.exclude(pk=exclude_invitation)
    return Membership.objects.filter(is_active=True).count() + held.count()


def seat_limit(farm_id: int) -> int:
    sub = Subscription.objects.select_related("plan").filter(farm_id=farm_id).first()
    return sub.plan.max_people if sub else 0  # no subscription: no seats


def refresh_people(farm_id: int) -> None:
    """Called by ``Membership.save``: the platform counter follows the farm's own rows."""
    FarmUsage.objects.update_or_create(
        farm_id=farm_id, defaults={"people": Membership.objects.filter(is_active=True).count()}
    )


def require_seat(*, exclude_invitation: int | None = None) -> None:
    """Raise unless one more person fits. Takes the farm's usage row first, so two people being
    added at once cannot both take the last seat."""
    from apps.accounts.services import UserError  # services imports this module

    farm_id = require_farm_id()
    with transaction.atomic():
        FarmUsage.objects.select_for_update().get_or_create(farm_id=farm_id)
        used, limit = seats_used(exclude_invitation=exclude_invitation), seat_limit(farm_id)
        if used >= limit:
            raise UserError(
                f"Your plan allows {limit} people and {used} seats are in use (waiting "
                "invitations hold a seat). Deactivate someone, revoke an invitation, or ask for "
                "a bigger plan."
            )
