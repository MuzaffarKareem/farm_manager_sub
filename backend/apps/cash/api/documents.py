"""Opening balances, transfers, adjustments and counts over HTTP (FR-K3..K6)."""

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
from apps.cash import services
from apps.cash.models import CashAdjustment, CashCount, CashOpeningBalance, Transfer
from apps.cash.services import CashError
from apps.core.api import approve_if_owner, body, handled, idempotent, parse_date

ERRORS = (CashError, approvals.ApprovalError)
STATE = (approvals.InvalidState, approvals.Overdraft)  # answered 409: the books say no right now


def _base(doc: Any) -> dict[str, Any]:
    return {
        "id": doc.pk,
        "doc_type": doc.doc_type,
        "number": doc.number,
        "doc_date": doc.doc_date.isoformat(),
        "status": doc.status,
        "memo": doc.memo,
        "summary": doc.describe(),
    }


def ser_cob(d: CashOpeningBalance) -> dict[str, Any]:
    return {
        **_base(d),
        "financial_account_id": d.financial_account_id,
        "financial_account": d.financial_account.name,
        "amount": f"{d.amount:.2f}",
    }


def ser_trf(d: Transfer) -> dict[str, Any]:
    return {
        **_base(d),
        "from_account_id": d.from_account_id,
        "from_account": d.from_account.name,
        "to_account_id": d.to_account_id,
        "to_account": d.to_account.name,
        "amount": f"{d.amount:.2f}",
    }


def ser_adj(d: CashAdjustment) -> dict[str, Any]:
    return {
        **_base(d),
        "financial_account_id": d.financial_account_id,
        "financial_account": d.financial_account.name,
        "direction": d.direction,
        "amount": f"{d.amount:.2f}",
        "count_id": d.count_id,
    }


def ser_count(c: CashCount) -> dict[str, Any]:
    return {
        "id": c.pk,
        "financial_account_id": c.financial_account_id,
        "financial_account": c.financial_account.name,
        "count_date": c.count_date.isoformat(),
        "notes": {str(ln.denomination): ln.quantity for ln in c.lines.order_by("-denomination")},
        "coins": f"{c.coins:.2f}",
        "counted_total": f"{c.counted_total:.2f}",
        "books_total": f"{c.books_total:.2f}",
        "difference": f"{c.difference:.2f}",
        "memo": c.memo,
    }


def _filters(request: Request, qs: Any) -> Any:
    p = request.query_params
    if p.get("from"):
        qs = qs.filter(doc_date__gte=parse_date(p["from"], CashError, "From"))
    if p.get("to"):
        qs = qs.filter(doc_date__lte=parse_date(p["to"], CashError, "To"))
    if p.get("status"):
        qs = qs.filter(status=p["status"])
    return qs


def _listing(rows: list[Any], serialize: Any) -> Response:
    counted = [r for r in rows if r.status in (Status.PENDING, Status.APPROVED)]
    return Response(
        {
            "rows": [serialize(r) for r in rows],
            "count": len(counted),
            "total": f"{sum((r.amount for r in counted), Decimal('0.00')):.2f}",
        }
    )


def _edit(request: Request, doc: Any, keys: dict[str, str]) -> None:
    """PATCH: map request keys to document fields and edit while pending (audited)."""
    data = body(request)
    changes: dict[str, Any] = {}
    for key, field in keys.items():
        if key in data:
            changes[field] = data[key]
    if "doc_date" in data:
        changes["doc_date"] = parse_date(data["doc_date"], CashError)
    approvals.edit_pending(doc, actor=request.user, **changes)


# --- opening balances ---------------------------------------------------------------------------


@api_view(["GET", "POST"])
@permission_classes([HasPermission("cash.view", write="cash.create")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def opening_balances(request: Request) -> Response:
    if request.method == "GET":
        qs = _filters(request, CashOpeningBalance.objects.select_related("financial_account"))
        return _listing(list(qs.order_by("-doc_date", "-id")), ser_cob)
    d = body(request)
    doc = services.create_opening_balance(
        actor=request.user,
        financial_account_id=d.get("financial_account_id"),
        amount=d.get("amount"),
        doc_date=parse_date(d.get("doc_date"), CashError),
        memo=str(d.get("memo", "")),
    )
    doc = approve_if_owner(request, doc)
    return Response(ser_cob(doc), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("cash.view", write="cash.create")])
@handled(*ERRORS, conflict=STATE)
def opening_balance_detail(request: Request, pk: int) -> Response:
    doc = get_object_or_404(CashOpeningBalance.objects.select_related("financial_account"), pk=pk)
    if request.method == "PATCH":
        _edit(
            request,
            doc,
            {"memo": "memo", "amount": "amount", "financial_account_id": "financial_account"},
        )
        doc = get_object_or_404(
            CashOpeningBalance.objects.select_related("financial_account"), pk=pk
        )
    return Response(ser_cob(doc))


# --- transfers ----------------------------------------------------------------------------------


@api_view(["GET", "POST"])
@permission_classes([HasPermission("cash.view", write="cash.create")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def transfers(request: Request) -> Response:
    if request.method == "GET":
        qs = _filters(request, Transfer.objects.select_related("from_account", "to_account"))
        return _listing(list(qs.order_by("-doc_date", "-id")), ser_trf)
    d = body(request)
    doc = services.create_transfer(
        actor=request.user,
        from_account_id=d.get("from_account_id"),
        to_account_id=d.get("to_account_id"),
        amount=d.get("amount"),
        doc_date=parse_date(d.get("doc_date"), CashError),
        memo=str(d.get("memo", "")),
    )
    doc = approve_if_owner(request, doc)
    return Response(ser_trf(doc), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("cash.view", write="cash.create")])
@handled(*ERRORS, conflict=STATE)
def transfer_detail(request: Request, pk: int) -> Response:
    qs = Transfer.objects.select_related("from_account", "to_account")
    doc = get_object_or_404(qs, pk=pk)
    if request.method == "PATCH":
        _edit(
            request,
            doc,
            {
                "memo": "memo",
                "amount": "amount",
                "from_account_id": "from_account",
                "to_account_id": "to_account",
            },
        )
        doc = get_object_or_404(qs, pk=pk)
    return Response(ser_trf(doc))


# --- adjustments --------------------------------------------------------------------------------


@api_view(["GET", "POST"])
@permission_classes([HasPermission("cash.view", write="cash.create")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def adjustments(request: Request) -> Response:
    if request.method == "GET":
        qs = _filters(request, CashAdjustment.objects.select_related("financial_account"))
        return _listing(list(qs.order_by("-doc_date", "-id")), ser_adj)
    d = body(request)
    doc = services.create_adjustment(
        actor=request.user,
        financial_account_id=d.get("financial_account_id"),
        direction=d.get("direction"),
        amount=d.get("amount"),
        doc_date=parse_date(d.get("doc_date"), CashError),
        memo=str(d.get("memo", "")),
        count_id=d.get("count_id"),
    )
    doc = approve_if_owner(request, doc)
    return Response(ser_adj(doc), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("cash.view", write="cash.create")])
@handled(*ERRORS, conflict=STATE)
def adjustment_detail(request: Request, pk: int) -> Response:
    qs = CashAdjustment.objects.select_related("financial_account")
    doc = get_object_or_404(qs, pk=pk)
    if request.method == "PATCH":
        _edit(
            request,
            doc,
            {
                "memo": "memo",
                "amount": "amount",
                "direction": "direction",
                "financial_account_id": "financial_account",
            },
        )
        doc = get_object_or_404(qs, pk=pk)
    return Response(ser_adj(doc))


# --- counts (no approval: they post nothing and never change) -----------------------------------


@api_view(["GET", "POST"])
@permission_classes([HasPermission("cash.view", write="cash.create")])
@handled(*ERRORS)
def counts(request: Request) -> Response:
    if request.method == "GET":
        qs = CashCount.objects.select_related("financial_account").order_by("-count_date", "-id")
        return Response([ser_count(c) for c in qs])
    d = body(request)
    count = services.create_count(
        actor=request.user,
        financial_account_id=d.get("financial_account_id"),
        count_date=parse_date(d.get("count_date"), CashError, "Count date"),
        notes=d.get("notes"),
        coins=d.get("coins"),
        memo=str(d.get("memo", "")),
    )
    return Response(ser_count(count), status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([HasPermission("cash.view", write="cash.create")])
def count_detail(request: Request, pk: int) -> Response:
    return Response(
        ser_count(get_object_or_404(CashCount.objects.select_related("financial_account"), pk=pk))
    )
