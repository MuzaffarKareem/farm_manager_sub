from __future__ import annotations

from typing import Any

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import HasAnyPermission, HasPermission, codes_of
from apps.accounts.codes import DOC_TYPE_VIEW_CODE, VIEW_CODES
from apps.accounts.models import Membership
from apps.approvals import registry, services
from apps.approvals.models import FinancialDocument, Status
from apps.ledger.services import LedgerError


def _serialize(doc: FinancialDocument, usernames: dict[int, str]) -> dict[str, Any]:
    return {
        "doc_type": doc.doc_type,
        "id": doc.pk,
        "number": doc.number,
        "doc_date": doc.doc_date.isoformat(),
        "status": doc.status,
        "memo": doc.memo,
        "summary": doc.describe(),
        "created_by": usernames.get(doc.created_by_id, ""),
        "decision_reason": doc.decision_reason,
    }


def _usernames() -> dict[int, str]:
    return dict(Membership.objects.values_list("person_id", "farm_username"))


@api_view(["GET"])
@permission_classes([HasAnyPermission(*VIEW_CODES)])
def queue(request: Request) -> Response:
    """Pending documents, oldest first (FR-A7), of the types the person may view (decision 4)."""
    names = _usernames()
    held = codes_of(request)

    def visible(doc_type: str) -> bool:
        code = DOC_TYPE_VIEW_CODE.get(doc_type)  # a type with no listed code needs every view code
        return code in held if code else set(VIEW_CODES) <= held

    rows = [
        _serialize(doc, names)
        for model in registry.all_types().values()
        if visible(model.doc_type)
        for doc in model.objects.filter(status=Status.PENDING)
    ]
    rows.sort(key=lambda r: (r["doc_date"], r["number"]))
    return Response(rows)


@api_view(["POST"])
@permission_classes([HasPermission("approvals.decide")])
def decide(request: Request, doc_type: str, pk: int, action: str) -> Response:
    """Approve, reject, cancel or reverse. Owner only; the service checks again."""
    model = registry.get_type(doc_type)
    if model is None:
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    doc = get_object_or_404(model.objects, pk=pk)  # other farms' documents: 404
    reason = str(request.data.get("reason", "")) if hasattr(request.data, "get") else ""
    actor = request.user
    try:
        if action == "approve":
            doc = services.approve(doc, actor=actor)
        elif action == "reject":
            doc = services.reject(doc, actor=actor, reason=reason)
        elif action == "cancel":
            doc = services.cancel(doc, actor=actor, reason=reason)
        elif action == "reverse":
            doc = services.reverse(doc, actor=actor, reason=reason)
        else:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    except services.NotOwner as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
    except (services.InvalidState, services.Overdraft) as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
    except (services.ApprovalError, LedgerError) as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(_serialize(doc, _usernames()))
