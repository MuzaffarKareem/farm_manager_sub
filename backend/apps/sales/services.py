"""Invoice creation and editing (FR-S1..S7, FR-C5). Approval is done by apps/approvals."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction

from apps.approvals import services as approvals
from apps.masters.models import Customer, Item, Unit
from apps.masters.services import MasterError, to_money

from .models import CustomerOpeningBalance, Invoice, InvoiceLine, InvoiceLinePart
from .pricing import PricingError, egg_amount, feed_amount

if TYPE_CHECKING:
    pass

ZERO = Decimal("0.00")
EGG_PARTS = ("box", "tray", "egg")


class SalesError(ValueError):
    """A sales rule was broken (bad input). Mapped to a 400 answer."""


def _int(value: Any, what: str) -> int:
    if value in (None, ""):
        return 0
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise SalesError(f"{what} must be a whole number")
    try:
        number = int(value)
    except ValueError as exc:
        raise SalesError(f"{what} must be a whole number") from exc
    if number < 0 or str(number) != str(value).strip().lstrip("+"):
        raise SalesError(f"{what} must be a whole number, zero or more")
    return number


def build_lines(raw_lines: Any, *, for_return: bool = False) -> list[dict[str, Any]]:
    """Validate the typed lines and price them. Nothing is written. A return may name an item
    that has since been deactivated: it was sold, so it can come back."""
    if not isinstance(raw_lines, list) or not raw_lines:
        raise SalesError(
            "A return needs at least one line"
            if for_return
            else "An invoice needs at least one line"
        )
    units = {u.code: u for u in Unit.objects.all()}
    built: list[dict[str, Any]] = []
    for position, raw in enumerate(raw_lines, start=1):
        if not isinstance(raw, dict):
            raise SalesError(f"Line {position} is not valid")
        item = Item.objects.filter(pk=raw.get("item_id")).first()
        if item is None:
            raise SalesError(f"Line {position}: unknown item")
        if not item.is_active and not for_return:
            raise SalesError(f"Line {position}: {item.name} is inactive")  # FR-S7
        try:
            rate = to_money(raw.get("rate"), "Rate")
        except MasterError as exc:
            raise SalesError(f"Line {position}: {exc}") from exc
        parts_in = raw.get("parts") or {}
        if not isinstance(parts_in, dict):
            raise SalesError(f"Line {position}: parts are not valid")
        allowed = EGG_PARTS if item.kind == Item.Kind.EGG else ("bag",)
        stray = set(parts_in) - set(allowed)
        if stray:
            raise SalesError(
                f"Line {position}: {item.name} cannot be sold in {', '.join(sorted(stray))}"
            )
        quantities = {code: _int(parts_in.get(code), f"Line {position} {code}") for code in allowed}
        try:
            if item.kind == Item.Kind.EGG:
                amount = egg_amount(
                    rate, boxes=quantities["box"], trays=quantities["tray"], eggs=quantities["egg"]
                )
            else:
                amount = feed_amount(rate, bags=quantities["bag"])
        except PricingError as exc:
            raise SalesError(f"Line {position}: {exc}") from exc
        built.append(
            {
                "position": position,
                "item": item,
                "rate": rate,
                "amount": amount,
                "parts": [(units[c], q) for c, q in quantities.items() if q > 0],
            }
        )
    return built


def _discount(value: Any, lines_total: Decimal) -> Decimal:
    if value in (None, "", 0, "0"):
        return ZERO
    try:
        discount = to_money(value, "Discount")
    except MasterError as exc:
        raise SalesError(str(exc)) from exc
    if discount < 0:
        raise SalesError("Discount cannot be negative")
    if discount != 0 and discount >= lines_total:
        raise SalesError("Discount must be less than the invoice lines")
    return discount


def _active_customer(customer_id: Any) -> Customer:
    customer = Customer.objects.filter(pk=customer_id).first()
    if customer is None:
        raise SalesError("Unknown customer")
    if not customer.is_active:
        raise SalesError(f"{customer.name} is inactive")  # FR-S7, FR-C6
    return customer


def _write_lines(invoice: Invoice, built: list[dict[str, Any]]) -> Decimal:
    total = ZERO
    for b in built:
        line = InvoiceLine.objects.create(
            invoice=invoice,
            position=b["position"],
            item=b["item"],
            rate=b["rate"],
            amount=b["amount"],
        )
        for unit, quantity in b["parts"]:
            InvoiceLinePart.objects.create(line=line, unit=unit, quantity=quantity)
        total += b["amount"]
    return total


def create_invoice(
    *,
    actor: Any,
    customer_id: Any,
    doc_date: datetime.date,
    lines: Any,
    discount: Any = None,
    memo: str = "",
) -> Invoice:
    """Create a Pending invoice with its number (FR-S1). Payments are added in the same
    transaction by the payments service (M3c)."""
    with transaction.atomic():
        customer = _active_customer(customer_id)
        built = build_lines(lines)
        lines_total = sum((b["amount"] for b in built), ZERO)
        disc = _discount(discount, lines_total)
        invoice = approvals.create_document(
            Invoice,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            customer=customer,
            lines_total=lines_total,
            discount=disc,
            net_total=lines_total - disc,
        )
        _write_lines(invoice, built)
    return invoice


def apply_invoice_edit(invoice: Invoice, changes: dict[str, Any]) -> None:
    """Called by approvals.edit_pending on the locked, pending invoice (FR-S5)."""
    for plain in ("memo", "doc_date"):
        if plain in changes:
            setattr(invoice, plain, changes[plain])
    if "customer" in changes:
        value = changes["customer"]
        invoice.customer = _active_customer(getattr(value, "pk", value))
    if "lines" in changes:
        built = build_lines(changes["lines"])
        for old in invoice.lines.all():
            old.parts.all().delete()
        invoice.lines.all().delete()
        invoice.lines_total = _write_lines(invoice, built)
    if "discount" in changes or "lines" in changes:
        raw = changes.get("discount", invoice.discount)
        invoice.discount = _discount(raw, invoice.lines_total)
    invoice.net_total = invoice.lines_total - invoice.discount


def create_opening_balance(
    *, actor: Any, customer_id: Any, doc_date: datetime.date, amount: Any, memo: str = ""
) -> CustomerOpeningBalance:
    """Customer opening balance at go-live (FR-C5)."""
    with transaction.atomic():
        customer = _active_customer(customer_id)
        try:
            value = to_money(amount, "Amount")
        except MasterError as exc:
            raise SalesError(str(exc)) from exc
        if value <= 0:
            raise SalesError("Amount must be more than zero")
        return approvals.create_document(
            CustomerOpeningBalance,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            customer=customer,
            amount=value,
        )
