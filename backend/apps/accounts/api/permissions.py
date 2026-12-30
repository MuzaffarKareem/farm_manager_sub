"""HasPermission(code): the one guard of every route (FR-U-14). Owner, Admin and custom roles go
through the same function, so there is a single code path. M7a replaced IsFarmStaff/IsFarmOwner.

    @permission_classes([HasPermission("sales.view", write="sales.create")])

Reads (GET, HEAD, OPTIONS) need the first code; any other method needs ``write`` (or the first
code again when ``write`` is not given). A route with no ``HasPermission`` fails the guard test.
"""

from __future__ import annotations

from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from apps.accounts.codes import ALL_CODES, codes_for_role
from apps.accounts.models import Membership
from apps.accounts.support import SUPPORT_CODES
from apps.subscriptions.guards import read_only_reason

_CACHE_ATTR = "_farmledger_permission_codes"


def codes_of(request: Request) -> frozenset[str]:
    """Codes of the signed-in person in the request's farm, loaded once per request. A role
    change therefore takes effect on the person's next request (rule 7 of the M7 plan)."""
    inner = getattr(request, "_request", request)
    cached = getattr(inner, _CACHE_ATTR, None)
    if cached is not None:
        return cached  # type: ignore[no-any-return]
    codes: frozenset[str] = frozenset()
    user = request.user
    if getattr(inner, "support_grant", None) is not None:  # an operator under the Owner's grant
        setattr(inner, _CACHE_ATTR, SUPPORT_CODES)
        return SUPPORT_CODES
    if user and user.is_authenticated:
        membership = (
            Membership.objects.filter(person=user, is_active=True)
            .select_related("custom_role")
            .first()
        )
        if membership is not None:
            if membership.role == Membership.Role.CUSTOM:
                role = membership.custom_role
                custom = role.codes() if role is not None and role.is_active else frozenset()
                codes = codes_for_role(membership.role, custom)
            else:
                codes = codes_for_role(membership.role)
    setattr(inner, _CACHE_ATTR, codes)
    return codes


def has_code(request: Request, code: str) -> bool:
    return code in codes_of(request)


def HasPermission(  # noqa: N802
    code: str, *, write: str | None = None, when_read_only: bool = False
) -> type[BasePermission]:
    """Build the guard class for a code (DRF wants a class, so this is a small factory).

    A write also needs the farm's subscription to allow changes (SRS 18.2); ``when_read_only``
    is for the few writes that must work in every state (the Owner's cancel and keep)."""
    if code not in ALL_CODES or (write is not None and write not in ALL_CODES):
        raise ValueError(f"Unknown permission code: {code!r} / {write!r}")

    class _HasPermission(BasePermission):
        view_code = code
        write_code = write if write is not None else code

        guards_writes = not when_read_only

        def has_permission(self, request: Request, view: APIView) -> bool:
            safe = request.method in SAFE_METHODS
            if not has_code(request, self.view_code if safe else self.write_code):
                return False
            if not safe and not when_read_only:
                farm = getattr(request._request, "farm", None)
                reason = read_only_reason(farm.pk) if farm is not None else None
                if reason is not None:
                    self.message = {"detail": reason, "code": "farm_read_only"}
                    return False
            return True

    _HasPermission.__name__ = f"HasPermission[{code}{'/' + write if write else ''}]"
    return _HasPermission


def HasAnyPermission(*codes: str) -> type[BasePermission]:  # noqa: N802
    """For a route that filters its own answer by code (the approval queue): the person must hold
    at least one of the codes."""
    if not codes or any(c not in ALL_CODES for c in codes):
        raise ValueError(f"Unknown permission codes: {codes!r}")

    class _HasAnyPermission(BasePermission):
        any_codes = frozenset(codes)

        def has_permission(self, request: Request, view: APIView) -> bool:
            return bool(self.any_codes & codes_of(request))

    _HasAnyPermission.__name__ = "HasAnyPermission"
    return _HasAnyPermission
