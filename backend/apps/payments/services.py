"""Payments (FR-P1..P5) and payment lines on the invoice form (FR-S9, FR-S10, FR-A8)."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from django.db import transaction

from apps.approvals import services as approvals
from apps.approvals.models import Status
from apps.cash.models import FinancialAccount
from apps.masters.models import Customer
from apps.masters.services import MasterError, to_money
from apps.sales import services as sales
from apps.sales.models import Invoice
from apps.sales.services import SalesError

from .models import Payment


class PaymentError(ValueError):
    """A payment rule was broken (bad input). Mapped to a 400 answer."""


def _amount(value: Any) -> Decimal:
    try:
        amount = to_money(value, "Amount")
    except MasterError as exc:
        raise PaymentError(str(exc)) from exc
    if amount <= 0:
        raise PaymentError("Amount must be more than zero")
    return amount


def _account(account_id: Any) -> FinancialAccount:
    account = FinancialAccount.objects.filter(pk=account_id).first()
    if account is None:
        raise PaymentError("Unknown cash or bank account")
    if not account.is_active:
        raise PaymentError(f"{account.name} is inactive")
    return account


def _customer(customer_id: Any) -> Customer:
    customer = Customer.objects.filter(pk=customer_id).first()
    if customer is None:
        raise PaymentError("Unknown customer")
    if not customer.is_active:
        raise PaymentError(f"{customer.name} is inactive")
    return customer


def create_payment(
    *,
    actor: Any,
    customer_id: Any,
    financial_account_id: Any,
    amount: Any,
    doc_date: datetime.date,
    memo: str = "",
    invoice: Invoice | None = None,
) -> Payment:
    with transaction.atomic():
        return approvals.create_document(
            Payment,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            customer=_customer(customer_id),
            financial_account=_account(financial_account_id),
            amount=_amount(amount),
            invoice=invoice,
        )


def apply_payment_edit(payment: Payment, changes: dict[str, Any]) -> None:
    """Called by approvals.edit_pending on the locked, pending payment."""
    if payment.invoice_id is not None and ("customer" in changes or "doc_date" in changes):
        raise PaymentError(
            "A payment entered with an invoice follows that invoice's customer and date"
        )
    for plain in ("memo", "doc_date"):
        if plain in changes:
            setattr(payment, plain, changes[plain])
    if "customer" in changes:
        value = changes["customer"]
        payment.customer = _customer(getattr(value, "pk", value))
    if "financial_account" in changes:
        value = changes["financial_account"]
        payment.financial_account = _account(getattr(value, "pk", value))
    if "amount" in changes:
        payment.amount = _amount(changes["amount"])


# --- invoice + payment lines, all or nothing -------------------------------------------------


def _payment_lines(raw: Any) -> list[dict[str, Any]]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise PaymentError("Payment lines are not valid")
    lines = []
    for item in raw:
        if not isinstance(item, dict):
            raise PaymentError("Payment lines are not valid")
        lines.append(item)
    return lines


def create_invoice_with_payments(
    *, actor: Any, payments: Any = None, **invoice_fields: Any
) -> Invoice:
    """FR-S9: the invoice and its 'payment received' lines are saved together or not at all."""
    lines = _payment_lines(payments)
    with transaction.atomic():
        invoice = sales.create_invoice(actor=actor, **invoice_fields)
        for line in lines:
            create_payment(
                actor=actor,
                customer_id=invoice.customer_id,
                financial_account_id=line.get("financial_account_id"),
                amount=line.get("amount"),
                doc_date=invoice.doc_date,
                memo=f"Received with {invoice.number}",
                invoice=invoice,
            )
    return invoice


def edit_invoice_with_payments(
    invoice: Invoice, *, actor: Any, payments: Any = None, changes: dict[str, Any] | None = None
) -> Invoice:
    """Edit a pending invoice and its payment lines in one transaction (FR-S10).

    ``payments`` lists the pending payment lines wanted: a line with ``id`` changes that payment,
    one without adds a new payment, and a pending payment left out is cancelled with a reason
    (FR-A8). Approved payments can only be listed: naming one is refused, leaving it out keeps it.
    """
    changes = dict(changes or {})
    wanted = None if payments is None else _payment_lines(payments)
    with transaction.atomic():
        if (
            "customer" in changes
            and Payment.objects.filter(invoice=invoice, status=Status.APPROVED).exists()
        ):
            raise PaymentError(
                "An approved payment was received with this invoice; keep its customer"
            )
        if changes:
            invoice = approvals.edit_pending(invoice, actor=actor, **changes)
        elif invoice.status != Status.PENDING:
            raise approvals.InvalidState("Only pending documents can be edited")
        if wanted is None:
            _follow_invoice_date(invoice, actor)
            return invoice
        mine = {p.pk: p for p in Payment.objects.filter(invoice=invoice)}
        kept: set[int] = set()
        for line in wanted:
            pid = line.get("id")
            if pid is None:
                create_payment(
                    actor=actor,
                    customer_id=invoice.customer_id,
                    financial_account_id=line.get("financial_account_id"),
                    amount=line.get("amount"),
                    doc_date=invoice.doc_date,
                    memo=f"Received with {invoice.number}",
                    invoice=invoice,
                )
                continue
            payment = mine.get(pid)
            if payment is None:
                raise PaymentError("That payment does not belong to this invoice")
            if payment.status != Status.PENDING:
                raise PaymentError(
                    f"{payment.number} is {payment.status}; it cannot be edited here"
                )
            kept.add(payment.pk)
            edits: dict[str, Any] = {}
            if "financial_account_id" in line:
                edits["financial_account"] = line["financial_account_id"]
            if "amount" in line:
                edits["amount"] = line["amount"]
            if edits:
                approvals.edit_pending(payment, actor=actor, **edits)
        for pid, payment in mine.items():
            if pid not in kept and payment.status == Status.PENDING:
                approvals.cancel_by_creator(
                    payment, actor=actor, reason=f"Removed from {invoice.number} while editing"
                )
        _follow_invoice_date(invoice, actor)
    return invoice


def _follow_invoice_date(invoice: Invoice, actor: Any) -> None:
    """Payments entered with an invoice carry the invoice's date and customer."""
    for payment in Payment.objects.filter(invoice=invoice, status=Status.PENDING):
        if payment.doc_date != invoice.doc_date or payment.customer_id != invoice.customer_id:
            payment.doc_date = invoice.doc_date
            payment.customer_id = invoice.customer_id
            payment.save(update_fields=["doc_date", "customer"])


__all__ = [
    "PaymentError",
    "SalesError",
    "apply_payment_edit",
    "create_invoice_with_payments",
    "create_payment",
    "edit_invoice_with_payments",
]


# --- customer refunds (FR-P5) -------------------------------------------------------------------


def _credit_for_refund(customer_id: int, *, exclude_pk: int | None, live: bool) -> Decimal:
    """Credit the customer holds that a refund could take: the FIFO credit (refunds already
    approved are inside it). ``live`` also subtracts other pending refunds (creation check)."""
    from . import selectors
    from .models import CustomerRefund

    credit = selectors.customer_credit(customer_id)
    if live:
        pending = CustomerRefund.objects.filter(customer_id=customer_id, status=Status.PENDING)
        if exclude_pk is not None:
            pending = pending.exclude(pk=exclude_pk)
        credit -= sum((r.amount for r in pending), Decimal("0.00"))
    return credit


def _need_credit(customer_id: int, amount: Decimal, *, exclude_pk: int | None, live: bool) -> None:
    credit = _credit_for_refund(customer_id, exclude_pk=exclude_pk, live=live)
    if amount > credit:
        raise PaymentError(
            f"The customer's credit is {max(credit, Decimal('0.00')):,.2f}; "
            f"a refund of {amount:,.2f} is more than that"
        )


def check_refund_within_credit(refund: Any) -> None:
    """At approval, under the customer lock: only approved documents count."""
    from apps.approvals.services import InvalidState

    try:
        _need_credit(refund.customer_id, refund.amount, exclude_pk=refund.pk, live=False)
    except PaymentError as exc:
        raise InvalidState(str(exc)) from exc


def create_refund(
    *,
    actor: Any,
    customer_id: Any,
    financial_account_id: Any,
    amount: Any,
    doc_date: datetime.date,
    memo: str = "",
) -> Any:
    from .models import CustomerRefund

    with transaction.atomic():
        customer = _customer(customer_id)
        money = _amount(amount)
        Customer.objects.select_for_update().get(pk=customer.pk)  # serialise with other refunds
        _need_credit(customer.pk, money, exclude_pk=None, live=True)
        return approvals.create_document(
            CustomerRefund,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            customer=customer,
            financial_account=_account(financial_account_id),
            amount=money,
        )


def apply_refund_edit(refund: Any, changes: dict[str, Any]) -> None:
    for plain in ("memo", "doc_date"):
        if plain in changes:
            setattr(refund, plain, changes[plain])
    if "customer" in changes:
        value = changes["customer"]
        refund.customer = _customer(getattr(value, "pk", value))
    if "financial_account" in changes:
        value = changes["financial_account"]
        refund.financial_account = _account(getattr(value, "pk", value))
    if "amount" in changes:
        refund.amount = _amount(changes["amount"])
    _need_credit(refund.customer_id, refund.amount, exclude_pk=refund.pk, live=True)
