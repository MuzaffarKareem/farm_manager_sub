"""Invitations the Owner hands over by word of mouth (FR-U-7). The code is returned ONCE, when
it is created; lists show state only."""

from __future__ import annotations

from typing import Any

from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts import services
from apps.accounts.api.permissions import HasPermission
from apps.accounts.models import Invitation
from apps.approvals.services import NotOwner
from apps.core.api import body, handled

ERRORS = (services.UserError, NotOwner)


def _state(i: Invitation) -> str:
    if i.used_at is not None:
        return "used"
    if i.revoked_at is not None:
        return "revoked"
    return "expired" if i.expires_at <= timezone.now() else "waiting"


def _row(i: Invitation) -> dict[str, Any]:
    return {
        "id": i.pk,
        "role": i.role,
        "role_name": i.custom_role.name if i.custom_role else i.get_role_display(),
        "state": _state(i),
        "created_at": i.created_at.isoformat(),
        "expires_at": i.expires_at.isoformat(),
        "used_by": (i.used_by.display_name if i.used_by else None),
    }


@api_view(["GET", "POST"])
@permission_classes([HasPermission("users.view", write="users.manage")])
@handled(*ERRORS)
def invitations(request: Request) -> Response:
    if request.method == "GET":
        rows = Invitation.objects.select_related("custom_role", "used_by").order_by("-id")
        return Response([_row(i) for i in rows])
    d = body(request)
    invitation, code = services.create_invitation(
        actor=request.user, role=d.get("role"), custom_role_id=d.get("custom_role_id")
    )
    return Response({**_row(invitation), "code": code}, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([HasPermission("users.manage")])
@handled(*ERRORS)
def invitation_revoke(request: Request, pk: int) -> Response:
    invitation = services.revoke_invitation(actor=request.user, invitation_id=pk)
    return Response(_row(invitation))
