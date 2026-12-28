from __future__ import annotations

from typing import Any

from django.contrib.auth import authenticate, login, logout
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts import lockout, services, twostep
from apps.accounts.api.permissions import codes_of
from apps.accounts.features import feature_value, features_of
from apps.accounts.models import Membership, PersonFarm
from apps.console.announcements import live_for as live_announcements
from apps.core.api import body, handled
from apps.core.clientaddr import client_address
from apps.farms.branding import branding_of
from apps.farms.models import FarmDomain
from apps.subscriptions.guards import may_sign_in, sign_in_message
from apps.subscriptions.services import current_state as subscription_state
from apps.subscriptions.summary import banner, summary

# One message whether the name, the password or the farm is wrong (FR-U-2).
BAD_LOGIN = {"detail": "Wrong username or password."}
CODE_NEEDED = {"detail": "Enter the code from your authenticator app.", "code_required": True}
CODE_WRONG = {"detail": "That code is not right.", "code_required": True}


def _address(request: Any) -> str:
    """The caller's address as the web server sees it. Behind a proxy the proxy must pass the
    real address on as REMOTE_ADDR, or set TRUSTED_PROXY_COUNT (apps/core/clientaddr.py)."""
    return client_address(request)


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
    username = str(data.get("username", ""))
    address = _address(http_request)
    if lockout.is_locked(lockout.SIGNIN, username, address):  # same answer as a wrong password
        return Response(BAD_LOGIN, status=status.HTTP_400_BAD_REQUEST)
    person = authenticate(
        http_request, farm_username=username, password=str(data.get("password", ""))
    )
    if person is None:
        lockout.record_failure(lockout.SIGNIN, username, address)
        return Response(BAD_LOGIN, status=status.HTTP_400_BAD_REQUEST)
    if twostep.is_enabled(person):  # the password was right; now the code (FR-U-11)
        code = str(data.get("code", "")).strip()
        if not code:
            return Response(CODE_NEEDED, status=status.HTTP_400_BAD_REQUEST)
        if not twostep.verify(person, code):
            lockout.record_failure(lockout.SIGNIN, username, address)
            return Response(CODE_WRONG, status=status.HTTP_400_BAD_REQUEST)
    lockout.clear(lockout.SIGNIN, username)
    membership = Membership.objects.filter(person=person, is_active=True).first()
    state = subscription_state(http_request.farm.pk)  # type: ignore[attr-defined]
    if membership is None or not may_sign_in(membership.role, state):
        return Response({"detail": sign_in_message(state)}, status=status.HTTP_403_FORBIDDEN)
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

    farm_id: int = request._request.farm.pk  # type: ignore[attr-defined]
    grant = getattr(request._request, "support_grant", None)
    operator = getattr(request.user, "login_name", "")
    if grant is not None:  # the operator inside a support session: the banner shows on every screen
        return Response(
            {
                "farm_username": operator,
                "role": "support",
                "role_name": "Support",
                "permissions": sorted(codes_of(request)),
                "farm": branding_of(request._request.farm)["name"],  # type: ignore[attr-defined]
                "branding": branding_of(request._request.farm),  # type: ignore[attr-defined]
                "currency_label": request._request.farm.currency_label,  # type: ignore[attr-defined]
                "address": "",
                "phone": "",
                "features": {
                    k: v != "off"
                    for k, v in features_of(request._request.farm.pk).items()  # type: ignore[attr-defined]
                },
                "support": {"operator": operator, "ends_at": grant.ends_at.isoformat()},
            }
        )

    membership = (
        Membership.objects.select_related("custom_role")
        .filter(person=request.user, is_active=True)
        .first()
    )
    if membership is None:  # deactivated while signed in: the session is over
        return Response({"detail": "Sign in again."}, status=status.HTTP_403_FORBIDDEN)
    custom = membership.custom_role
    role_name = custom.name if custom else membership.get_role_display()
    profile = FarmProfile.objects.defer("logo").first()  # what documents print under the name
    brand = branding_of(request._request.farm)  # type: ignore[attr-defined]
    return Response(
        {
            "farm_username": membership.farm_username,
            "role": membership.role,
            "role_name": role_name,
            # Comfort for the menu only (FR-U-15): the server guards every route.
            "permissions": sorted(codes_of(request)),
            "farm": brand["name"],
            "branding": brand,
            "currency_label": brand["currency_label"],
            "address": profile.address if profile else "",
            "phone": profile.phone if profile else "",
            # What the plan includes, so screens can hide what would only be refused.
            "features": {k: v != "off" for k, v in features_of(farm_id).items()},
            "must_change_password": bool(request.user.must_change_password),  # type: ignore[union-attr]
            "two_step": {
                "enabled": twostep.is_enabled(request.user),  # type: ignore[arg-type]
                "required": twostep_required(request.user, membership.role, farm_id),
            },
            "announcements": live_announcements(farm_id),
            # The banner every screen shows (SRS 18.2); the Owner's page has the detail.
            "subscription": _banner(farm_id, membership.role),
        }
    )


def _banner(farm_id: int, role: str) -> dict[str, Any]:
    info = summary(farm_id)
    return {"state": info["state"] if info else None, "banner": banner(info, role)}


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def farm_info(request: Request) -> Response:
    """What the sign-in page shows: only THIS farm's own name (FR-BR1)."""
    farm = request._request.farm  # type: ignore[attr-defined]
    info = branding_of(farm)
    return Response(
        {
            "name": info["name"],
            "currency_label": farm.currency_label,
            "palette": info["palette"],
            "tokens": info["tokens"],
            "logo": info["logo"],
        }
    )


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_protect
@handled(services.UserError)
def join(request: Request) -> Response:
    """A new person joins THIS farm with an invitation code, a username and a password."""
    d = body(request)
    address = _address(request._request)
    if lockout.is_locked(lockout.JOIN, "", address):
        return Response({"detail": services.INVALID_INVITATION}, status=400)
    try:
        services.join_with_invitation(
            code=d.get("code"),
            farm_username=d.get("farm_username"),
            password=d.get("password"),
            display_name=d.get("display_name", ""),
        )
    except services.UserError as exc:
        if str(exc) == services.INVALID_INVITATION:  # only bad CODES count, not weak passwords
            lockout.record_failure(lockout.JOIN, "", address)
        # Answer here (not re-raise): the failure row must be committed with the request.
        return Response({"detail": str(exc)}, status=400)
    return Response({"detail": "Welcome. Sign in with your new username."}, status=201)


@api_view(["POST"])
@handled(services.UserError)
def accept_invitation_view(request: Request) -> Response:
    """A person who already has a login joins a second farm, found from its address."""
    d = body(request)
    caller = _address(request._request)
    if lockout.is_locked(lockout.JOIN, "", caller):
        return Response({"detail": services.INVALID_INVITATION}, status=400)
    try:
        services.accept_invitation(
            person=request.user,
            address=d.get("address"),
            code=d.get("code"),
            farm_username=d.get("farm_username"),
        )
    except services.UserError as exc:
        if str(exc) == services.INVALID_INVITATION:
            lockout.record_failure(lockout.JOIN, "", caller)
        return Response({"detail": str(exc)}, status=400)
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


# --- two-step sign-in (FR-U-11) -----------------------------------------------------------------


def twostep_required(person: Any, role: str, farm_id: int) -> bool:
    """The Owner of a farm whose plan says ``required_owner`` must have it on."""
    return (
        role == "owner"
        and feature_value(farm_id, "two_step") == "required_owner"
        and not twostep.is_enabled(person)
    )


def _account_label(request: Request) -> tuple[str, str]:
    m = Membership.objects.filter(person=request.user, is_active=True).first()
    brand = branding_of(request._request.farm)["name"]  # type: ignore[attr-defined]
    return (m.farm_username if m else "user"), str(brand)


@api_view(["GET"])
def two_step_status(request: Request) -> Response:
    return Response(
        {
            "enabled": twostep.is_enabled(request.user),  # type: ignore[arg-type]
            "backup_codes_left": twostep.remaining_backup_codes(request.user),  # type: ignore[arg-type]
        }
    )


@api_view(["POST"])
@handled(twostep.TwoStepError)
def two_step_setup(request: Request) -> Response:
    account, issuer = _account_label(request)
    return Response(twostep.begin_setup(request.user, account, issuer))  # type: ignore[arg-type]


@api_view(["POST"])
@handled(twostep.TwoStepError)
def two_step_confirm(request: Request) -> Response:
    codes = twostep.confirm_setup(request.user, body(request).get("code"))  # type: ignore[arg-type]
    return Response({"backup_codes": codes})


@api_view(["POST"])
@handled(twostep.TwoStepError)
def two_step_disable(request: Request) -> Response:
    farm_id: int = request._request.farm.pk  # type: ignore[attr-defined]
    m = Membership.objects.filter(person=request.user, is_active=True).first()
    if (
        m is not None
        and m.role == "owner"
        and feature_value(farm_id, "two_step") == "required_owner"
    ):
        raise twostep.TwoStepError("Your plan requires two-step sign-in for the Owner.")
    d = body(request)
    twostep.disable(request.user, d.get("password"), d.get("code"))  # type: ignore[arg-type]
    return Response({"detail": "Two-step sign-in is off."})
