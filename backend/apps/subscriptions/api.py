"""The Owner's view of the farm's own subscription (FR-B7) and the cancel switch (FR-B4)."""

from __future__ import annotations

from typing import Any

from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import HasPermission
from apps.approvals.services import NotOwner, require_owner
from apps.audit import services as audit
from apps.core.api import body, handled

from . import cycle
from . import services as s
from .summary import page

# The Owner may always see the page and always cancel or keep: even a suspended or cancelled
# farm must be able to say what it wants (``when_read_only``).
GUARD = HasPermission("subscription.manage", when_read_only=True)


def _farm_id(request: Request) -> int:
    return int(request._request.farm.pk)  # type: ignore[attr-defined]


@api_view(["GET"])
@permission_classes([GUARD])
def subscription(request: Request) -> Response:
    return Response(page(_farm_id(request)))


def _change(request: Request, call: Any, action: str) -> Response:
    require_owner(request.user, when_read_only=True)
    farm_id = _farm_id(request)
    before = (page(farm_id)).get("state")
    call(farm_id, actor=request.user)
    after = page(farm_id)
    audit.record(
        request.user, action, "Subscription", farm_id, {"state": before}, {"state": after["state"]}
    )
    return Response(after)


@api_view(["POST"])
@permission_classes([GUARD])
@handled(s.SubscriptionError, NotOwner)
def cancel(request: Request) -> Response:
    if body(request).get("confirm") is not True:
        raise s.SubscriptionError("Confirm that you want to cancel.")
    return _change(request, s.cancel, "subscription.cancel")


@api_view(["POST"])
@permission_classes([GUARD])
@handled(s.SubscriptionError, NotOwner)
def keep(request: Request) -> Response:
    return _change(request, s.keep, "subscription.keep")


@api_view(["POST"])
@permission_classes([GUARD])
@handled(s.SubscriptionError, NotOwner)
def plan(request: Request) -> Response:
    code = str(body(request).get("plan", ""))

    def choose(farm_id: int, *, actor: Any) -> None:
        cycle.choose_plan(farm_id, code, actor=actor)

    return _change(request, choose, "subscription.choose_plan")
