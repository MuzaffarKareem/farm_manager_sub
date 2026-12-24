from __future__ import annotations

from typing import Any

from django.contrib.auth import authenticate, login, logout
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts import services
from apps.accounts.api.permissions import codes_of
from apps.accounts.models import Membership, PersonFarm
from apps.core.api import body, handled
from apps.farms.models import FarmDomain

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


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_protect
@handled(services.UserError)
def join(request: Request) -> Response:
    """A new person joins THIS farm with an invitation code, a username and a password."""
    d = body(request)
    services.join_with_invitation(
        code=d.get("code"),
        farm_username=d.get("farm_username"),
        password=d.get("password"),
        display_name=d.get("display_name", ""),
    )
    return Response({"detail": "Welcome. Sign in with your new username."}, status=201)


@api_view(["POST"])
@handled(services.UserError)
def accept_invitation_view(request: Request) -> Response:
    """A person who already has a login joins a second farm, found from its address."""
    d = body(request)
    services.accept_invitation(
        person=request.user,
        address=d.get("address"),
        code=d.get("code"),
        farm_username=d.get("farm_username"),
    )
    return Response(
        {"detail": "You can now sign in to that farm with the new username."}, status=201
    )


@api_view(["GET"])
def my_farms(request: Request) -> Response:
    """The farm switcher (FR-U-3): each of the person's farms with its own address. Sessions are
    host-only, so a switch is a link to the other address, where they sign in."""
    current = request._request.farm.pk  # type: ignore[attr-defined]
    farm_ids = PersonFarm.objects.filter(person_id=int(request.user.pk or 0)).values_list(
        "farm_id", flat=True
    )
    rows: list[dict[str, Any]] = []
    for domain in (
        FarmDomain.objects.filter(farm_id__in=list(farm_ids)).select_related("farm").order_by("id")
    ):
        if any(r["id"] == domain.farm_id for r in rows):
            continue  # the first address of a farm is its main one
        rows.append(
            {
                "id": domain.farm_id,
                "name": domain.farm.name,
                "host": domain.host,
                "current": domain.farm_id == current,
            }
        )
    rows.sort(key=lambda r: (not r["current"], r["name"].lower()))
    return Response(rows)


@api_view(["POST"])
@handled(services.UserError)
def change_password(request: Request) -> Response:
    from django.contrib.auth import update_session_auth_hash

    d = body(request)
    services.change_own_password(
        person=request.user, current=d.get("current_password"), new=d.get("new_password")
    )
    update_session_auth_hash(request._request, request.user)  # type: ignore[arg-type]  # keep THIS session signed in
    return Response({"detail": "Password changed."})
