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
from apps.core.api import body, handled, idempotent
from apps.payments import selectors as receivables
from apps.payments import services as payment_services
from apps.payments.services import PaymentError
from apps.sales import selectors, services
from apps.sales.models import CustomerOpeningBalance, Invoice
from apps.sales.services import SalesError


def _date(value: Any, what: str = "Date") -> datetime.date:
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise SalesError(f"{what} must be YYYY-MM-DD") from exc


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def serialize_invoice(
    invoice: Invoice, *, detail: bool = False, settlement: dict[str, Any] | None = None
) -> dict[str, Any]:
    from apps.payments.models import Payment

    data: dict[str, Any] = {
        "id": invoice.pk,
        "doc_type": "INV",
        "number": invoice.number,
        "doc_date": invoice.doc_date.isoformat(),
        "status": invoice.status,
        "memo": invoice.memo,
        "customer_id": invoice.customer_id,
        "customer": invoice.customer.name,
        "lines_total": _money(invoice.lines_total),
        "discount": _money(invoice.discount),
        "net_total": _money(invoice.net_total),
        "paid": None,
        "due": None,
        "paid_status": None,  # known only once approved (FIFO is computed from approved documents)
    }
    if settlement is not None:
        data["paid"], data["due"] = _money(settlement["paid"]), _money(settlement["due"])
        data["paid_status"] = settlement["paid_status"]
    if detail:
        data["payments"] = [
            {
                "id": p.pk,
                "number": p.number,
                "status": p.status,
                "amount": _money(p.amount),
                "financial_account_id": p.financial_account_id,
                "financial_account": p.financial_account.name,
            }
            for p in Payment.objects.filter(invoice=invoice)
            .select_related("financial_account")
            .order_by("id")
        ]
        data["lines"] = [
            {
                "position": ln.position,
                "item_id": ln.item_id,
                "item": ln.item.name,
                "rate": _money(ln.rate),
                "amount": _money(ln.amount),
                "parts": {p.unit.code: p.quantity for p in ln.parts.all()},
            }
            for ln in invoice.lines.select_related("item")
            .prefetch_related("parts__unit")
            .order_by("position")
        ]
    return data


def _detail(pk: int) -> dict[str, Any]:
    invoice = get_object_or_404(Invoice.objects.select_related("customer"), pk=pk)
    settled = receivables.invoice_settlement([invoice.customer_id]).get(invoice.pk)
    return serialize_invoice(invoice, detail=True, settlement=settled)


@api_view(["GET", "POST"])
@permission_classes([HasPermission("sales.view", write="sales.create")])
@idempotent
@handled(SalesError, PaymentError, approvals.ApprovalError)
def invoices(request: Request) -> Response:
    if request.method == "GET":
        qs = Invoice.objects.select_related("customer").order_by("-doc_date", "-id")
        params = request.query_params
        if params.get("from"):
            qs = qs.filter(doc_date__gte=_date(params["from"], "From"))
        if params.get("to"):
            qs = qs.filter(doc_date__lte=_date(params["to"], "To"))
        if params.get("customer"):
            qs = qs.filter(customer_id=params["customer"])
        rows = list(qs)
        settled = receivables.invoice_settlement({r.customer_id for r in rows})
        if params.get("paid_status"):
            rows = [
                r
                for r in rows
                if (settled.get(r.pk) or {}).get("paid_status") == params["paid_status"]
            ]
        counted = [r for r in rows if r.status in (Status.PENDING, Status.APPROVED)]
        return Response(
            {
                "rows": [serialize_invoice(r, settlement=settled.get(r.pk)) for r in rows],
                "count": len(counted),
                "total": _money(sum((r.net_total for r in counted), Decimal("0.00"))),
                "still_owed": _money(
                    sum(
                        (Decimal(str(settled[r.pk]["due"])) for r in rows if r.pk in settled),
                        Decimal("0.00"),
                    )
                ),
            }
        )
    data = body(request)
    invoice = payment_services.create_invoice_with_payments(
        payments=data.get("payments"),
        actor=request.user,
        customer_id=data.get("customer_id"),
        doc_date=_date(data.get("doc_date")),
        lines=data.get("lines"),
        discount=data.get("discount"),
        memo=str(data.get("memo", "")),
    )
    # The Owner's own entry is created and approved in one step (FR-A6).
    if (
        data.get("approve_now")
        and Membership.objects.filter(
            person=request.user, role=Membership.Role.OWNER, is_active=True
        ).exists()
    ):
        from apps.payments.models import Payment

        invoice = approvals.approve(invoice, actor=request.user)
        for payment in Payment.objects.filter(invoice=invoice, status=Status.PENDING):
            approvals.approve(payment, actor=request.user)
    return Response(_detail(invoice.pk), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("sales.view", write="sales.create")])
@handled(SalesError, PaymentError, approvals.ApprovalError, conflict=(approvals.InvalidState,))
def invoice_detail(request: Request, pk: int) -> Response:
    invoice = get_object_or_404(Invoice.objects.select_related("customer"), pk=pk)
    if request.method == "PATCH":
        data = body(request)
        changes: dict[str, Any] = {}
        for key in ("memo", "discount", "lines"):
            if key in data:
                changes[key] = data[key]
        if "doc_date" in data:
            changes["doc_date"] = _date(data["doc_date"])
        if "customer_id" in data:
            changes["customer"] = data["customer_id"]
        payment_services.edit_invoice_with_payments(
            invoice, actor=request.user, payments=data.get("payments"), changes=changes
        )
    return Response(_detail(pk))


@api_view(["GET"])
@permission_classes([HasPermission("sales.create")])
def last_rates(request: Request) -> Response:
    return Response({str(k): _money(v) for k, v in selectors.last_rates().items()})


@api_view(["GET", "POST"])
@permission_classes([HasPermission("sales.view", write="sales.create")])
@idempotent
@handled(SalesError, approvals.ApprovalError)
def opening_balances(request: Request) -> Response:
    if request.method == "GET":
        rows = CustomerOpeningBalance.objects.select_related("customer").order_by(
            "-doc_date", "-id"
        )
        return Response(
            [
                {
                    "id": r.pk,
                    "doc_type": "OB",
                    "number": r.number,
                    "status": r.status,
                    "doc_date": r.doc_date.isoformat(),
                    "customer_id": r.customer_id,
                    "customer": r.customer.name,
                    "amount": _money(r.amount),
                }
                for r in rows
            ]
        )
    data = body(request)
    ob = services.create_opening_balance(
        actor=request.user,
        customer_id=data.get("customer_id"),
        doc_date=_date(data.get("doc_date")),
        amount=data.get("amount"),
        memo=str(data.get("memo", "")),
    )
    return Response(
        {
            "id": ob.pk,
            "doc_type": "OB",
            "number": ob.number,
            "status": ob.status,
            "amount": _money(ob.amount),
        },
        status=status.HTTP_201_CREATED,
    )
