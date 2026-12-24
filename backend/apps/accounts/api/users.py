"""People and roles of the farm (SRS 17). Reading needs ``users.view`` (Owner and Admin);
every change needs ``users.manage`` (Owner only) and the service checks again."""

from __future__ import annotations

from typing import Any

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts import services
from apps.accounts.api.permissions import HasPermission
from apps.accounts.codes import MODULES, OPTIONAL, OWNER_ONLY, USERS_VIEW
from apps.accounts.models import Membership, Role
from apps.approvals.services import NotOwner
from apps.core.api import body, handled
from apps.partners.models import Partner

ERRORS = (services.UserError, NotOwner)
GUARD = HasPermission("users.view", write="users.manage")


def _person(m: Membership, partners: dict[int, Partner], me_id: object) -> dict[str, Any]:
    partner = partners.get(m.pk)
    return {
        "id": m.pk,
        "farm_username": m.farm_username,
        "display_name": m.person.display_name,
        "role": m.role,
        "role_name": m.custom_role.name if m.custom_role else m.get_role_display(),
        "custom_role_id": m.custom_role_id,
        "is_active": m.is_active,
        "partner_id": partner.pk if partner else None,
        "partner": partner.name if partner else None,
        "is_you": m.person_id == me_id,
    }


def _one(m: Membership, me_id: object) -> dict[str, Any]:
    partners = {p.membership_id: p for p in Partner.objects.filter(membership_id=m.pk)}
    return _person(m, partners, me_id)


@api_view(["GET", "POST"])
@permission_classes([GUARD])
@handled(*ERRORS)
def users(request: Request) -> Response:
    if request.method == "GET":
        partners = {p.membership_id: p for p in Partner.objects.exclude(membership__isnull=True)}
        rows = Membership.objects.select_related("person", "custom_role").order_by(
            "-is_active", "farm_username"
        )
        return Response([_person(m, partners, request.user.pk) for m in rows])
    d = body(request)
    membership = services.add_user(
        actor=request.user,
        farm_username=d.get("farm_username"),
        password=d.get("password"),
        role=d.get("role"),
        custom_role_id=d.get("custom_role_id"),
        display_name=d.get("display_name", ""),
    )
    return Response(_one(membership, request.user.pk), status=status.HTTP_201_CREATED)


@api_view(["PATCH"])
@permission_classes([GUARD])
@handled(*ERRORS)
def user_detail(request: Request, pk: int) -> Response:
    d = body(request)
    membership = services.change_role(
        actor=request.user,
        membership_id=pk,
        role=d.get("role"),
        custom_role_id=d.get("custom_role_id"),
    )
    return Response(_one(membership, request.user.pk))


@api_view(["POST"])
@permission_classes([HasPermission("users.manage")])
@handled(*ERRORS)
def user_set_active(request: Request, pk: int, action: str) -> Response:
    if action not in ("activate", "deactivate"):
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    membership = services.set_active(
        actor=request.user, membership_id=pk, active=action == "activate"
    )
    return Response(_one(membership, request.user.pk))


@api_view(["POST"])
@permission_classes([HasPermission("users.manage")])
@handled(*ERRORS)
def user_reset_password(request: Request, pk: int) -> Response:
    services.reset_password(
        actor=request.user, membership_id=pk, password=body(request).get("password")
    )
    return Response({"detail": "Password changed. The person must sign in again."})


@api_view(["PUT"])
@permission_classes([HasPermission("users.manage")])
@handled(*ERRORS)
def user_partner(request: Request, pk: int) -> Response:
    membership = services.link_partner(
        actor=request.user, membership_id=pk, partner_id=body(request).get("partner_id")
    )
    return Response(_one(membership, request.user.pk))


@api_view(["POST"])
@permission_classes([HasPermission("users.manage")])
@handled(*ERRORS)
def ownership(request: Request) -> Response:
    d = body(request)
    services.transfer_ownership(
        actor=request.user, membership_id=d.get("membership_id"), password=d.get("password")
    )
    return Response({"detail": "Ownership moved. You are now an Admin."})


# --- roles --------------------------------------------------------------------------------------


def _role(role: Role) -> dict[str, Any]:
    return {
        "id": role.pk,
        "name": role.name,
        "is_active": role.is_active,
        "codes": sorted(role.codes()),
        "people": Membership.objects.filter(custom_role=role, is_active=True).count(),
    }


@api_view(["GET", "POST"])
@permission_classes([GUARD])
@handled(*ERRORS)
def roles(request: Request) -> Response:
    if request.method == "GET":
        return Response([_role(r) for r in Role.objects.order_by("name")])
    d = body(request)
    role = services.create_role(actor=request.user, name=d.get("name"), codes=d.get("codes", []))
    return Response(_role(role), status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([HasPermission("users.view")])
def role_codes(request: Request) -> Response:
    """What the Owner can tick, grouped by module as in Appendix A (never the Owner-only codes)."""
    groups = [{"label": label, "view": view, "create": create} for label, view, create in MODULES]
    other = [{"code": c, "label": "Export this farm's data"} for c in OPTIONAL]
    other.append({"code": USERS_VIEW, "label": "See the list of people and roles"})
    return Response({"modules": groups, "other": other, "owner_only": list(OWNER_ONLY)})


@api_view(["PUT"])
@permission_classes([HasPermission("users.manage")])
@handled(*ERRORS)
def role_detail(request: Request, pk: int) -> Response:
    d = body(request)
    role = services.update_role(
        actor=request.user,
        role_id=pk,
        name=d.get("name"),
        codes=d.get("codes"),
        is_active=d.get("is_active"),
    )
    return Response(_role(role))
