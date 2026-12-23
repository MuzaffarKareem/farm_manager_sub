"""Simple role checks for M2. M7 replaces them with HasPermission and permission codes."""

from __future__ import annotations

from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from apps.accounts.models import Membership


def _has_role(request: Request, roles: tuple[str, ...]) -> bool:
    user = request.user
    return bool(
        user
        and user.is_authenticated
        and Membership.objects.filter(person=user, is_active=True, role__in=roles).exists()
    )


class IsFarmStaff(BasePermission):
    """Owner or Admin of the request's farm (rule 16: they see all of the farm's data)."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        return _has_role(request, (Membership.Role.OWNER, Membership.Role.ADMIN))


class IsFarmOwner(BasePermission):
    def has_permission(self, request: Request, view: APIView) -> bool:
        return _has_role(request, (Membership.Role.OWNER,))
