"""Sales returns over HTTP (FR-R1..R4)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import HasPermission
from apps.approvals import services as approvals
from apps.approvals.models import Status
from apps.core.api import approve_if_owner, body, handled, idempotent, parse_date
from apps.returns import services
from apps.returns.models import SalesReturn
from apps.returns.services import ReturnError
from apps.sales.models import Invoice

ERRORS = (ReturnError, approvals.ApprovalError)
STATE = (approvals.InvalidState,)


def ser_return(r: SalesReturn, *, detail: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": r.pk,
        "doc_type": "RET",
        "number": r.number,
        "doc_date": r.doc_date.isoformat(),
        "status": r.status,
        "memo": r.memo,
        "summary": r.describe(),
        "invoice_id": r.invoice_id,
        "invoice": r.invoice.number,
        "customer_id": r.customer_id,
        "customer": r.customer.name,
        "amount": f"{r.amount:.2f}",
    }
    if detail:
        data["lines"] = [
            {
                "position": ln.position,
                "item_id": ln.item_id,
                "item": ln.item.name,
                "rate": f"{ln.rate:.2f}",
                "amount": f"{ln.amount:.2f}",
                "parts": {p.unit.code: p.quantity for p in ln.parts.all()},
            }
            for ln in r.lines.select_related("item").prefetch_related("parts__unit")
        ]
    return data


def _qs() -> Any:
    return SalesReturn.objects.select_related("invoice", "customer")


@api_view(["GET", "POST"])
@permission_classes([HasPermission("returns.view", write="returns.create")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def returns(request: Request) -> Response:
    if request.method == "GET":
        qs = _qs().order_by("-doc_date", "-id")
        p = request.query_params
        if p.get("invoice"):
            qs = qs.filter(invoice_id=p["invoice"])
        if p.get("customer"):
            qs = qs.filter(customer_id=p["customer"])
        if p.get("from"):
            qs = qs.filter(doc_date__gte=parse_date(p["from"], ReturnError, "From"))
        if p.get("to"):
            qs = qs.filter(doc_date__lte=parse_date(p["to"], ReturnError, "To"))
        rows = list(qs)
        counted = [r for r in rows if r.status in (Status.PENDING, Status.APPROVED)]
        total = sum((r.amount for r in counted), Decimal("0.00"))
        return Response(
            {"rows": [ser_return(r) for r in rows], "count": len(counted), "total": f"{total:.2f}"}
        )
    d = body(request)
    doc = services.create_return(
        actor=request.user,
        invoice_id=d.get("invoice_id"),
        doc_date=parse_date(d.get("doc_date"), ReturnError),
        lines=d.get("lines"),
        memo=str(d.get("memo", "")),
    )
    doc = approve_if_owner(request, doc)
    return Response(
        ser_return(get_object_or_404(_qs(), pk=doc.pk), detail=True), status=status.HTTP_201_CREATED
    )


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("returns.view", write="returns.create")])
@handled(*ERRORS, conflict=STATE)
def return_detail(request: Request, pk: int) -> Response:
    doc = get_object_or_404(_qs(), pk=pk)
    if request.method == "PATCH":
        d = body(request)
        changes: dict[str, Any] = {k: d[k] for k in ("memo", "lines") if k in d}
        if "doc_date" in d:
            changes["doc_date"] = parse_date(d["doc_date"], ReturnError)
        approvals.edit_pending(doc, actor=request.user, **changes)
        doc = get_object_or_404(_qs(), pk=pk)
    return Response(ser_return(doc, detail=True))


@api_view(["GET"])
@permission_classes([HasPermission("returns.create")])
@handled(*ERRORS)
def returnable(request: Request) -> Response:
    """What can still come back from an invoice, with its rates (FR-R1, FR-R2)."""
    invoice = get_object_or_404(Invoice.objects, pk=request.query_params.get("invoice"))
    exclude = request.query_params.get("exclude")
    return Response(services.returnable(invoice, exclude_pk=int(exclude) if exclude else None))
