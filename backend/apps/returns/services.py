"""Sales returns and their limits (FR-R1..R4).

Limits, per invoice: for each item, the eggs (or Bags) returned may not exceed what the invoice
sold less earlier returns; and the money returned may not exceed the invoice's net total.
Checked when the return is typed (counting pending returns too) and again at approval, under
the customer and invoice locks (counting approved returns only), so two returns cannot both
use the same eggs.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from decimal import Decimal
from typing import Any

from django.db import transaction

from apps.approvals import services as approvals
from apps.approvals.models import Status
from apps.masters.models import Customer, Item
from apps.sales import services as sales
from apps.sales.models import Invoice, InvoiceLine, InvoiceLinePart
from apps.sales.services import SalesError

from .models import ReturnLine, ReturnLinePart, SalesReturn

ZERO = Decimal("0.00")


class ReturnError(ValueError):
    """A return rule was broken (bad input). Mapped to a 400 answer."""


def _units(parts: Any) -> int:
    """Eggs (or Bags, for feed) in a set of parts: Box 360, Tray 30, Egg 1, Bag 1."""
    return sum(p.quantity * (p.unit.eggs or 1) for p in parts)


def sold_units(invoice: Invoice) -> dict[int, int]:
    out: dict[int, int] = defaultdict(int)
    for part in InvoiceLinePart.objects.filter(line__invoice=invoice).select_related(
        "unit", "line"
    ):
        out[part.line.item_id] += part.quantity * (part.unit.eggs or 1)
    return out


def returned_units(
    invoice: Invoice, *, statuses: tuple[str, ...], exclude_pk: int | None = None
) -> dict[int, int]:
    out: dict[int, int] = defaultdict(int)
    parts = ReturnLinePart.objects.filter(
        line__sales_return__invoice=invoice, line__sales_return__status__in=statuses
    ).select_related("unit", "line")
    if exclude_pk is not None:
        parts = parts.exclude(line__sales_return_id=exclude_pk)
    for part in parts:
        out[part.line.item_id] += part.quantity * (part.unit.eggs or 1)
    return out


def returned_money(
    invoice: Invoice, *, statuses: tuple[str, ...], exclude_pk: int | None = None
) -> Decimal:
    qs = SalesReturn.objects.filter(invoice=invoice, status__in=statuses)
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    return sum((r.amount for r in qs), ZERO)


def returnable(invoice: Invoice, *, exclude_pk: int | None = None) -> dict[str, Any]:
    """What can still come back (shown on the return screen): per item the eggs/Bags left and
    the invoice rate, plus the money left (FR-R2). Pending returns count as used."""
    live = (Status.PENDING, Status.APPROVED)
    sold, back = sold_units(invoice), returned_units(invoice, statuses=live, exclude_pk=exclude_pk)
    used = returned_money(invoice, statuses=live, exclude_pk=exclude_pk)
    rates: dict[int, Decimal] = {}
    for line in InvoiceLine.objects.filter(invoice=invoice).order_by("position"):
        rates.setdefault(line.item_id, line.rate)
    items = {i.pk: i for i in Item.objects.filter(pk__in=sold)}
    return {
        "items": [
            {
                "item_id": pk,
                "item": items[pk].name,
                "kind": items[pk].kind,
                "sold": sold[pk],
                "returned": back.get(pk, 0),
                "left": sold[pk] - back.get(pk, 0),
                "rate": f"{rates[pk]:.2f}",
            }
            for pk in sorted(sold)
        ],
        "money_left": f"{invoice.net_total - used:.2f}",
    }


def _check_limits(
    invoice: Invoice,
    lines: list[dict[str, Any]],
    amount: Decimal,
    *,
    statuses: tuple[str, ...],
    exclude_pk: int | None,
) -> None:
    sold = sold_units(invoice)
    back = returned_units(invoice, statuses=statuses, exclude_pk=exclude_pk)
    asked: dict[int, int] = defaultdict(int)
    for b in lines:
        asked[b["item"].pk] += sum(q * (u.eggs or 1) for u, q in b["parts"])
    for item_id, units in asked.items():
        if item_id not in sold:
            name = next(b["item"].name for b in lines if b["item"].pk == item_id)
            raise ReturnError(f"{name} is not on {invoice.number}")
        left = sold[item_id] - back.get(item_id, 0)
        if units > left:
            name = next(b["item"].name for b in lines if b["item"].pk == item_id)
            raise ReturnError(
                f"{name}: {units} returned but only {max(left, 0)} left to return "
                f"on {invoice.number}"
            )
    room = invoice.net_total - returned_money(invoice, statuses=statuses, exclude_pk=exclude_pk)
    if amount > room:
        raise ReturnError(
            f"A return of {amount:,.2f} is more than the {max(room, ZERO):,.2f} still returnable "
            f"on {invoice.number}"
        )


def _write(sales_return: SalesReturn, built: list[dict[str, Any]]) -> Decimal:
    total = ZERO
    for b in built:
        line = ReturnLine.objects.create(
            sales_return=sales_return,
            position=b["position"],
            item=b["item"],
            rate=b["rate"],
            amount=b["amount"],
        )
        for unit, quantity in b["parts"]:
            ReturnLinePart.objects.create(line=line, unit=unit, quantity=quantity)
        total += b["amount"]
    return total


def _build(raw: Any) -> list[dict[str, Any]]:
    try:
        return sales.build_lines(raw, for_return=True)
    except SalesError as exc:
        raise ReturnError(str(exc)) from exc


def create_return(
    *, actor: Any, invoice_id: Any, doc_date: datetime.date, lines: Any, memo: str = ""
) -> SalesReturn:
    with transaction.atomic():
        found = Invoice.objects.filter(pk=invoice_id).first()
        if found is None:
            raise ReturnError("Unknown invoice")
        # rule 6: customer, then invoice
        Customer.objects.select_for_update().get(pk=found.customer_id)
        invoice = Invoice.objects.select_for_update().get(pk=found.pk)
        if invoice.status != Status.APPROVED:
            raise ReturnError(
                f"{invoice.number} is {invoice.status}; only approved invoices take returns"
            )
        if doc_date < invoice.doc_date:
            raise ReturnError("A return cannot be dated before its invoice")
        built = _build(lines)
        amount = sum((b["amount"] for b in built), ZERO)
        _check_limits(
            invoice, built, amount, statuses=(Status.PENDING, Status.APPROVED), exclude_pk=None
        )
        doc = approvals.create_document(
            SalesReturn,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            invoice=invoice,
            customer=invoice.customer,
            amount=amount,
        )
        _write(doc, built)
    return doc


def apply_return_edit(doc: SalesReturn, changes: dict[str, Any]) -> None:
    """Called by approvals.edit_pending on the locked, pending return."""
    for plain in ("memo", "doc_date"):
        if plain in changes:
            setattr(doc, plain, changes[plain])
    if doc.doc_date < doc.invoice.doc_date:
        raise ReturnError("A return cannot be dated before its invoice")
    if "lines" in changes:
        built = _build(changes["lines"])
        amount = sum((b["amount"] for b in built), ZERO)
        _check_limits(
            doc.invoice,
            built,
            amount,
            statuses=(Status.PENDING, Status.APPROVED),
            exclude_pk=doc.pk,
        )
        ReturnLinePart.objects.filter(line__sales_return=doc).delete()
        doc.lines.all().delete()
        doc.amount = _write(doc, built)


def check_return_at_approval(doc: SalesReturn) -> None:
    """Under the customer and invoice locks: the invoice is still approved and, with the
    returns already approved, this one stays inside the limits."""
    from apps.approvals.services import InvalidState

    invoice = Invoice.objects.get(pk=doc.invoice_id)
    if invoice.status != Status.APPROVED:
        raise InvalidState(f"{invoice.number} is {invoice.status}; it cannot take a return")
    built = [
        {
            "item": ln.item,
            "parts": [(p.unit, p.quantity) for p in ln.parts.select_related("unit")],
        }
        for ln in doc.lines.select_related("item")
    ]
    try:
        _check_limits(invoice, built, doc.amount, statuses=(Status.APPROVED,), exclude_pk=doc.pk)
    except ReturnError as exc:
        raise InvalidState(str(exc)) from exc


def approved_returns(invoice_id: int) -> list[str]:
    return list(
        SalesReturn.objects.filter(invoice_id=invoice_id, status=Status.APPROVED).values_list(
            "number", flat=True
        )
    )
