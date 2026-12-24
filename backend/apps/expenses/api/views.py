"""Expenses, money in, reimbursements and heads over HTTP (FR-E1..E4, FR-K7)."""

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
from apps.expenses import selectors, services
from apps.expenses.models import Expense, ExpenseHead, MoneyIn, Reimbursement
from apps.expenses.services import ExpenseError
from apps.partners import services as partners

ERRORS = (ExpenseError, approvals.ApprovalError)
STATE = (approvals.InvalidState, approvals.Overdraft)


def _base(doc: Any) -> dict[str, Any]:
    return {
        "id": doc.pk,
        "doc_type": doc.doc_type,
        "number": doc.number,
        "doc_date": doc.doc_date.isoformat(),
        "status": doc.status,
        "memo": doc.memo,
        "summary": doc.describe(),
        "amount": f"{doc.amount:.2f}",
    }


def ser_expense(d: Expense) -> dict[str, Any]:
    return {
        **_base(d),
        "head_id": d.head_id,
        "head": d.head.name,
        "financial_account_id": d.financial_account_id,
        "paid_by_partner_id": d.paid_by_partner_id,
    }


def ser_reimbursement(d: Reimbursement) -> dict[str, Any]:
    balance = partners.balances(d.partner_id)["payable"]
    return {
        **_base(d),
        "partner_id": d.partner_id,
        "partner": d.partner.name,
        "financial_account_id": d.financial_account_id,
        "overpaid": balance < 0,  # FR-E3: flagged, not blocked
    }


def ser_money_in(d: MoneyIn) -> dict[str, Any]:
    return {
        **_base(d),
        "financial_account_id": d.financial_account_id,
        "head_id": d.head_id,
    }


def _window(request: Request, qs: Any) -> Any:
    p = request.query_params
    if p.get("from"):
        qs = qs.filter(doc_date__gte=parse_date(p["from"], ExpenseError, "From"))
    if p.get("to"):
        qs = qs.filter(doc_date__lte=parse_date(p["to"], ExpenseError, "To"))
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
    data = body(request)
    changes: dict[str, Any] = {field: data[key] for key, field in keys.items() if key in data}
    if "doc_date" in data:
        changes["doc_date"] = parse_date(data["doc_date"], ExpenseError)
    approvals.edit_pending(doc, actor=request.user, **changes)


# --- heads --------------------------------------------------------------------------------------


@api_view(["GET", "POST"])
@permission_classes([HasPermission("masters.view", write="masters.change")])
@idempotent
@handled(ExpenseError, approvals.ApprovalError)
def heads(request: Request) -> Response:
    if request.method == "GET":
        rows = ExpenseHead.objects.select_related("account").order_by("account__code")
        return Response(
            [
                {"id": h.pk, "name": h.name, "code": h.account.code, "is_active": h.is_active}
                for h in rows
            ]
        )
    head = services.create_head(actor=request.user, name=body(request).get("name"))
    return Response(
        {"id": head.pk, "name": head.name, "code": head.account.code, "is_active": head.is_active},
        status=status.HTTP_201_CREATED,
    )


@api_view(["POST"])
@permission_classes([HasPermission("masters.change")])
@handled(ExpenseError, approvals.ApprovalError)
def head_active(request: Request, pk: int, action: str) -> Response:
    if action not in ("activate", "deactivate"):
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    head = get_object_or_404(ExpenseHead.objects, pk=pk)
    head = services.set_head_active(head, actor=request.user, active=action == "activate")
    return Response({"id": head.pk, "is_active": head.is_active})


@api_view(["GET"])
@permission_classes([HasPermission("expenses.view")])
@handled(ExpenseError)
def totals(request: Request) -> Response:
    p = request.query_params
    start = parse_date(p["from"], ExpenseError, "From") if p.get("from") else None
    end = parse_date(p["to"], ExpenseError, "To") if p.get("to") else None
    rows = selectors.totals_by_head(start, end)
    grand = sum((Decimal(str(r["total"])) for r in rows), Decimal("0.00"))
    return Response({"rows": rows, "total": f"{grand:.2f}"})


# --- expenses -----------------------------------------------------------------------------------


@api_view(["GET", "POST"])
@permission_classes([HasPermission("expenses.view", write="expenses.create")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def expenses(request: Request) -> Response:
    if request.method == "GET":
        qs = _window(
            request, Expense.objects.select_related("head", "financial_account", "paid_by_partner")
        )
        if request.query_params.get("head"):
            qs = qs.filter(head_id=request.query_params["head"])
        return _listing(list(qs.order_by("-doc_date", "-id")), ser_expense)
    d = body(request)
    doc = services.create_expense(
        actor=request.user,
        head_id=d.get("head_id"),
        amount=d.get("amount"),
        doc_date=parse_date(d.get("doc_date"), ExpenseError),
        memo=str(d.get("memo", "")),
        financial_account_id=d.get("financial_account_id"),
        paid_by_partner_id=d.get("paid_by_partner_id"),
    )
    return Response(ser_expense(approve_if_owner(request, doc)), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("expenses.view", write="expenses.create")])
@handled(*ERRORS, conflict=STATE)
def expense_detail(request: Request, pk: int) -> Response:
    qs = Expense.objects.select_related("head", "financial_account", "paid_by_partner")
    doc = get_object_or_404(qs, pk=pk)
    if request.method == "PATCH":
        _edit(
            request,
            doc,
            {
                "memo": "memo",
                "amount": "amount",
                "head_id": "head",
                "financial_account_id": "financial_account",
                "paid_by_partner_id": "paid_by_partner",
            },
        )
        doc = get_object_or_404(qs, pk=pk)
    return Response(ser_expense(doc))


# --- reimbursements -----------------------------------------------------------------------------


@api_view(["GET", "POST"])
@permission_classes([HasPermission("expenses.view", write="expenses.create")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def reimbursements(request: Request) -> Response:
    if request.method == "GET":
        qs = _window(request, Reimbursement.objects.select_related("partner"))
        if request.query_params.get("partner"):
            qs = qs.filter(partner_id=request.query_params["partner"])
        return _listing(list(qs.order_by("-doc_date", "-id")), ser_reimbursement)
    d = body(request)
    doc = services.create_reimbursement(
        actor=request.user,
        partner_id=d.get("partner_id"),
        financial_account_id=d.get("financial_account_id"),
        amount=d.get("amount"),
        doc_date=parse_date(d.get("doc_date"), ExpenseError),
        memo=str(d.get("memo", "")),
    )
    return Response(
        ser_reimbursement(approve_if_owner(request, doc)), status=status.HTTP_201_CREATED
    )


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("expenses.view", write="expenses.create")])
@handled(*ERRORS, conflict=STATE)
def reimbursement_detail(request: Request, pk: int) -> Response:
    qs = Reimbursement.objects.select_related("partner")
    doc = get_object_or_404(qs, pk=pk)
    if request.method == "PATCH":
        _edit(
            request,
            doc,
            {
                "memo": "memo",
                "amount": "amount",
                "partner_id": "partner",
                "financial_account_id": "financial_account",
            },
        )
        doc = get_object_or_404(qs, pk=pk)
    return Response(ser_reimbursement(doc))


# --- money in -----------------------------------------------------------------------------------


@api_view(["GET", "POST"])
@permission_classes([HasPermission("expenses.view", write="expenses.create")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def money_in(request: Request) -> Response:
    if request.method == "GET":
        qs = _window(request, MoneyIn.objects.select_related("financial_account", "head"))
        return _listing(list(qs.order_by("-doc_date", "-id")), ser_money_in)
    d = body(request)
    doc = services.create_money_in(
        actor=request.user,
        financial_account_id=d.get("financial_account_id"),
        amount=d.get("amount"),
        doc_date=parse_date(d.get("doc_date"), ExpenseError),
        memo=d.get("memo"),
        head_id=d.get("head_id"),
    )
    return Response(ser_money_in(approve_if_owner(request, doc)), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("expenses.view", write="expenses.create")])
@handled(*ERRORS, conflict=STATE)
def money_in_detail(request: Request, pk: int) -> Response:
    qs = MoneyIn.objects.select_related("financial_account", "head")
    doc = get_object_or_404(qs, pk=pk)
    if request.method == "PATCH":
        _edit(
            request,
            doc,
            {
                "memo": "memo",
                "amount": "amount",
                "head_id": "head",
                "financial_account_id": "financial_account",
            },
        )
        doc = get_object_or_404(qs, pk=pk)
    return Response(ser_money_in(doc))
