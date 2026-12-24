from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import HasPermission
from apps.accounts.models import Membership
from apps.approvals import services as approvals
from apps.approvals.models import Status
from apps.core.api import approve_if_owner, body, handled, idempotent
from apps.masters.services import MasterError, to_money
from apps.payments import selectors, services
from apps.payments.models import CustomerRefund, Payment
from apps.payments.services import PaymentError


def serialize_payment(p: Payment) -> dict[str, Any]:
    return {
        "id": p.pk,
        "doc_type": "PAY",
        "number": p.number,
        "doc_date": p.doc_date.isoformat(),
        "status": p.status,
        "memo": p.memo,
        "customer_id": p.customer_id,
        "customer": p.customer.name,
        "financial_account_id": p.financial_account_id,
        "financial_account": p.financial_account.name,
        "amount": f"{p.amount:.2f}",
        "invoice_id": p.invoice_id,
    }


def _date(value: Any, what: str = "Date") -> datetime.date:
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise PaymentError(f"{what} must be YYYY-MM-DD") from exc


def _qs() -> Any:
    return Payment.objects.select_related("customer", "financial_account")


@api_view(["GET", "POST"])
@permission_classes([HasPermission("payments.view", write="payments.create")])
@idempotent
@handled(PaymentError, approvals.ApprovalError)
def payments(request: Request) -> Response:
    if request.method == "GET":
        qs = _qs().order_by("-doc_date", "-id")
        params = request.query_params
        if params.get("from"):
            qs = qs.filter(doc_date__gte=_date(params["from"], "From"))
        if params.get("to"):
            qs = qs.filter(doc_date__lte=_date(params["to"], "To"))
        if params.get("customer"):
            qs = qs.filter(customer_id=params["customer"])
        if params.get("account"):
            qs = qs.filter(financial_account_id=params["account"])
        rows = list(qs)
        counted = [r for r in rows if r.status in (Status.PENDING, Status.APPROVED)]
        return Response(
            {
                "rows": [serialize_payment(r) for r in rows],
                "count": len(counted),
                "total": f"{sum((r.amount for r in counted), Decimal('0.00')):.2f}",
            }
        )
    data = body(request)
    payment = services.create_payment(
        actor=request.user,
        customer_id=data.get("customer_id"),
        financial_account_id=data.get("financial_account_id"),
        amount=data.get("amount"),
        doc_date=_date(data.get("doc_date")),
        memo=str(data.get("memo", "")),
    )
    if (
        data.get("approve_now")
        and Membership.objects.filter(
            person=request.user, role=Membership.Role.OWNER, is_active=True
        ).exists()
    ):
        payment = approvals.approve(payment, actor=request.user)
    payment = get_object_or_404(_qs(), pk=payment.pk)
    return Response(serialize_payment(payment), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("payments.view", write="payments.create")])
@handled(PaymentError, approvals.ApprovalError, conflict=(approvals.InvalidState,))
def payment_detail(request: Request, pk: int) -> Response:
    payment = get_object_or_404(_qs(), pk=pk)
    if request.method == "PATCH":
        data = body(request)
        changes: dict[str, Any] = {}
        for key in ("memo", "amount"):
            if key in data:
                changes[key] = data[key]
        if "doc_date" in data:
            changes["doc_date"] = _date(data["doc_date"])
        if "customer_id" in data:
            changes["customer"] = data["customer_id"]
        if "financial_account_id" in data:
            changes["financial_account"] = data["financial_account_id"]
        approvals.edit_pending(payment, actor=request.user, **changes)
        payment = get_object_or_404(_qs(), pk=pk)
    return Response(serialize_payment(payment))


@api_view(["GET"])
@permission_classes([HasPermission("payments.create")])
@handled(PaymentError)
def preview(request: Request) -> Response:
    """What a payment would settle, oldest first (FR-P4). Nothing is saved."""
    try:
        amount = to_money(request.query_params.get("amount"), "Amount")
    except MasterError as exc:
        raise PaymentError(str(exc)) from exc
    if amount <= 0:
        raise PaymentError("Amount must be more than zero")
    customer_id = request.query_params.get("customer")
    from apps.masters.models import Customer

    customer = get_object_or_404(Customer.objects, pk=customer_id)
    return Response(selectors.preview_payment(customer.pk, amount))


def serialize_refund(r: CustomerRefund) -> dict[str, Any]:
    return {
        "id": r.pk,
        "doc_type": "RFD",
        "number": r.number,
        "doc_date": r.doc_date.isoformat(),
        "status": r.status,
        "memo": r.memo,
        "summary": r.describe(),
        "customer_id": r.customer_id,
        "customer": r.customer.name,
        "financial_account_id": r.financial_account_id,
        "financial_account": r.financial_account.name,
        "amount": f"{r.amount:.2f}",
    }


def _rqs() -> Any:
    return CustomerRefund.objects.select_related("customer", "financial_account")


@api_view(["GET", "POST"])
@permission_classes([HasPermission("payments.view", write="payments.create")])
@idempotent
@handled(
    PaymentError, approvals.ApprovalError, conflict=(approvals.InvalidState, approvals.Overdraft)
)
def refunds(request: Request) -> Response:
    if request.method == "GET":
        qs = _rqs().order_by("-doc_date", "-id")
        params = request.query_params
        if params.get("customer"):
            qs = qs.filter(customer_id=params["customer"])
        if params.get("from"):
            qs = qs.filter(doc_date__gte=_date(params["from"], "From"))
        if params.get("to"):
            qs = qs.filter(doc_date__lte=_date(params["to"], "To"))
        rows = list(qs)
        counted = [r for r in rows if r.status in (Status.PENDING, Status.APPROVED)]
        return Response(
            {
                "rows": [serialize_refund(r) for r in rows],
                "count": len(counted),
                "total": f"{sum((r.amount for r in counted), Decimal('0.00')):.2f}",
            }
        )
    data = body(request)
    refund = services.create_refund(
        actor=request.user,
        customer_id=data.get("customer_id"),
        financial_account_id=data.get("financial_account_id"),
        amount=data.get("amount"),
        doc_date=_date(data.get("doc_date")),
        memo=str(data.get("memo", "")),
    )
    refund = approve_if_owner(request, refund)
    return Response(
        serialize_refund(get_object_or_404(_rqs(), pk=refund.pk)), status=status.HTTP_201_CREATED
    )


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("payments.view", write="payments.create")])
@handled(PaymentError, approvals.ApprovalError, conflict=(approvals.InvalidState,))
def refund_detail(request: Request, pk: int) -> Response:
    refund = get_object_or_404(_rqs(), pk=pk)
    if request.method == "PATCH":
        data = body(request)
        changes: dict[str, Any] = {k: data[k] for k in ("memo", "amount") if k in data}
        if "doc_date" in data:
            changes["doc_date"] = _date(data["doc_date"])
        if "customer_id" in data:
            changes["customer"] = data["customer_id"]
        if "financial_account_id" in data:
            changes["financial_account"] = data["financial_account_id"]
        approvals.edit_pending(refund, actor=request.user, **changes)
        refund = get_object_or_404(_rqs(), pk=pk)
    return Response(serialize_refund(refund))
