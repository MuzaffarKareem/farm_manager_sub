"""Support access views (SRS 17.7): the Owner's switch, the operator's token exchange."""

from __future__ import annotations

from typing import Any

from django.contrib.auth import login
from django.views.decorators.csrf import csrf_protect
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts import support
from apps.accounts.api.permissions import HasPermission
from apps.accounts.models import Person, SupportAccessGrant
from apps.accounts.services import UserError
from apps.approvals.services import NotOwner
from apps.audit import services as audit
from apps.core.api import body, handled


def _row(g: SupportAccessGrant) -> dict[str, Any]:
    return {
        "id": g.pk,
        "granted_by": g.granted_by.display_name or "",
        "starts_at": g.starts_at.isoformat(),
        "ends_at": g.ends_at.isoformat(),
        "ended_at": g.ended_at.isoformat() if g.ended_at else None,
    }


def _state(farm_id: int) -> dict[str, Any]:
    active = support.active_grant(farm_id)
    history = SupportAccessGrant.objects.filter(farm_id=farm_id).select_related("granted_by")
    return {
        "active": _row(active) if active else None,
        "history": [_row(g) for g in history.order_by("-id")[:20]],
        "default_hours": support.DEFAULT_HOURS,
        "max_hours": support.MAX_HOURS,
    }


@api_view(["GET"])
@permission_classes([HasPermission("users.manage")])
def support_status(request: Request) -> Response:
    return Response(_state(request._request.farm.pk))  # type: ignore[attr-defined]


@api_view(["POST"])
@permission_classes([HasPermission("users.manage", when_read_only=True)])
@handled(UserError, NotOwner)
def support_allow(request: Request) -> Response:
    support.allow(actor=request.user, hours=body(request).get("hours"))
    return Response(_state(request._request.farm.pk), status=status.HTTP_201_CREATED)  # type: ignore[attr-defined]


@api_view(["POST"])
@permission_classes([HasPermission("users.manage", when_read_only=True)])
@handled(UserError, NotOwner)
def support_end(request: Request) -> Response:
    support.end(actor=request.user)
    return Response(_state(request._request.farm.pk))  # type: ignore[attr-defined]


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_protect
def support_enter(request: Request) -> Response:
    """Farm address: the operator exchanges the platform's token for a read-only session."""
    http_request = request._request
    farm = http_request.farm  # type: ignore[attr-defined]
    try:
        operator, grant = support.redeem_token(body(request).get("token"), farm.pk)
    except UserError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
    login(http_request, operator, backend="apps.accounts.backends.MembershipBackend")
    session = http_request.session
    session["farm_id"] = farm.pk
    session["support_grant_id"] = grant.pk
    session.set_expiry(0)  # gone when the browser closes; the grant limits it anyway
    audit.record(operator, "support.enter", "SupportAccessGrant", grant.pk)
    return Response({"detail": "ok", "ends_at": grant.ends_at.isoformat()})


class IsOperator(BasePermission):
    def has_permission(self, request: Request, view: Any) -> bool:
        user = request.user
        return bool(user and user.is_authenticated and getattr(user, "is_platform", False))


@api_view(["POST"])
@permission_classes([IsOperator])
def support_token(request: Request) -> Response:
    """Platform address: a one-minute token for one farm that has allowed support."""
    try:
        operator: Person = request.user  # type: ignore[assignment]
        token = support.make_token(
            operator=operator, farm_id=int(body(request).get("farm_id") or 0)
        )
    except ValueError:
        return Response({"detail": "Send farm_id as a number"}, status=status.HTTP_400_BAD_REQUEST)
    except UserError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
    return Response({"token": token, "valid_seconds": support.TOKEN_SECONDS})
