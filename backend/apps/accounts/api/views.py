from __future__ import annotations

from typing import Any

from django.contrib.auth import authenticate, login, logout
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import codes_of
from apps.accounts.models import Membership

# One message whether the name, the password or the farm is wrong (FR-U-2).
BAD_LOGIN = {"detail": "Wrong username or password."}


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
@ensure_csrf_cookie
def csrf(request: Request) -> Response:
    return Response({"detail": "ok"})


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_protect  # login is CSRF-protected too (NF4)
def login_view(request: Request) -> Response:
    http_request = request._request
    data: dict[str, Any] = dict(request.data) if hasattr(request.data, "keys") else {}
    data = {k: (v[0] if isinstance(v, list) else v) for k, v in data.items()}
    person = authenticate(
        http_request,
        farm_username=str(data.get("username", "")),
        password=str(data.get("password", "")),
    )
    if person is None:
        return Response(BAD_LOGIN, status=status.HTTP_400_BAD_REQUEST)
    login(http_request, person, backend="apps.accounts.backends.MembershipBackend")
    http_request.session["farm_id"] = http_request.farm.pk  # type: ignore[attr-defined]
    if not data.get("keep_signed_in"):
        http_request.session.set_expiry(0)  # session-only
    else:
        http_request.session.set_expiry(30 * 24 * 3600)
    return Response({"detail": "ok"})


@api_view(["POST"])
def logout_view(request: Request) -> Response:
    logout(request._request)
    return Response({"detail": "ok"})


@api_view(["GET"])
def me(request: Request) -> Response:
    from apps.farms.models import FarmProfile

    membership = (
        Membership.objects.select_related("custom_role")
        .filter(person=request.user, is_active=True)
        .first()
    )
    if membership is None:  # deactivated while signed in: the session is over
        return Response({"detail": "Sign in again."}, status=status.HTTP_403_FORBIDDEN)
    custom = membership.custom_role
    role_name = custom.name if custom else membership.get_role_display()
    profile = FarmProfile.objects.first()  # what documents print under the farm name
    return Response(
        {
            "farm_username": membership.farm_username,
            "role": membership.role,
            "role_name": role_name,
            # Comfort for the menu only (FR-U-15): the server guards every route.
            "permissions": sorted(codes_of(request)),
            "farm": request._request.farm.name,  # type: ignore[attr-defined]
            "address": profile.address if profile else "",
            "phone": profile.phone if profile else "",
        }
    )


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def farm_info(request: Request) -> Response:
    """What the sign-in page shows: only THIS farm's own name (FR-BR1)."""
    farm = request._request.farm  # type: ignore[attr-defined]
    return Response({"name": farm.name, "currency_label": farm.currency_label})
