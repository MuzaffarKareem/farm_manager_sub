"""Sales reports (FR-RP2, RP3, RP8 sales and payments, RP13).

Basis: approved invoices by invoice date, less approved sales returns by return date. A
reversed document is not counted at all (it nets out, as if never made). Amounts on item lines
are before the invoice discount; the discount is shown on its own.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.db.models import F, IntegerField, Sum, Value
from django.db.models.functions import Coalesce

from apps.approvals.models import Status
from apps.masters.models import Customer, Item
from apps.payments.models import CustomerRefund, Payment
from apps.returns.models import ReturnLinePart, SalesReturn
from apps.sales.models import Invoice, InvoiceLine, InvoiceLinePart

from .report import ZERO, Column, Report

BOX = 360
TRAY = 30  # 1 Box = 12 Trays = 360 Eggs
Range = tuple[datetime.date, datetime.date]
_UNITS = Coalesce(F("unit__eggs"), Value(1), output_field=IntegerField()) * F("quantity")
TOTAL = "Total"
COUNTS = ("invoices", "eggs_sold", "eggs_returned")
MONEY = frozenset({"gross", "discount", "returns", "net"})


def split_eggs(eggs: int) -> tuple[int, int, int]:
    """Eggs as Boxes, Trays and loose Eggs (1 Box = 12 Trays = 360 Eggs, so a Tray is 30)."""
    return eggs // BOX, (eggs % BOX) // TRAY, eggs % TRAY


def rate_per_box(amount: Decimal, eggs: int) -> Decimal:
    """Value of 360 eggs at this average, rounded half-up once."""
    if not eggs:
        return ZERO
    return (amount * BOX / eggs).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _invoices(span: Range) -> Any:
    return Invoice.objects.filter(status=Status.APPROVED, doc_date__range=span)


def _returns(span: Range) -> Any:
    return SalesReturn.objects.filter(status=Status.APPROVED, doc_date__range=span)


def _eggs_by(group: str, span: Range, kind: str | None = None) -> dict[Any, int]:
    """Units sold (eggs; Bags for feed) per ``group`` key."""
    qs = InvoiceLinePart.objects.filter(
        line__invoice__status=Status.APPROVED, line__invoice__doc_date__range=span
    )
    if kind:
        qs = qs.filter(line__item__kind=kind)
    return {r["g"]: r["n"] for r in qs.values(g=F(group)).annotate(n=Sum(_UNITS))}


def _returned_by(group: str, span: Range, kind: str | None = None) -> dict[Any, int]:
    qs = ReturnLinePart.objects.filter(
        line__sales_return__status=Status.APPROVED, line__sales_return__doc_date__range=span
    )
    if kind:
        qs = qs.filter(line__item__kind=kind)
    return {r["g"]: r["n"] for r in qs.values(g=F(group)).annotate(n=Sum(_UNITS))}


def _sum(rows: list[dict[str, Any]], key: str, money: bool | None = None) -> Any:
    """Total of one column. ``money`` says Decimal or whole numbers (needed for no rows)."""
    if money is None:
        money = bool(rows) and isinstance(rows[0][key], Decimal)
    return sum((r[key] for r in rows), ZERO if money else 0)


def daily_sales(span: Range) -> Report:
    days: dict[datetime.date, dict[str, Any]] = defaultdict(
        lambda: {
            "invoices": 0,
            "eggs_sold": 0,
            "eggs_returned": 0,
            "gross": ZERO,
            "discount": ZERO,
            "returns": ZERO,
        }
    )
    for r in (
        _invoices(span)
        .values("doc_date")
        .order_by()
        .annotate(n=Sum(Value(1)), gross=Sum("lines_total"), disc=Sum("discount"))
    ):
        d = days[r["doc_date"]]
        d["invoices"], d["gross"], d["discount"] = r["n"], r["gross"], r["disc"]
    for day, n in _eggs_by("line__invoice__doc_date", span, Item.Kind.EGG).items():
        days[day]["eggs_sold"] = n
    for r in _returns(span).values("doc_date").order_by().annotate(total=Sum("amount")):
        days[r["doc_date"]]["returns"] = r["total"]
    for day, n in _returned_by("line__sales_return__doc_date", span, Item.Kind.EGG).items():
        days[day]["eggs_returned"] = n
    rows = []
    for day in sorted(days):
        d = days[day]
        rows.append({"date": day, **d, "net": d["gross"] - d["discount"] - d["returns"]})
    totals = {k: _sum(rows, k, k in MONEY) for k in (*COUNTS, *sorted(MONEY))}
    totals["date"] = TOTAL
    return Report(
        key="daily-sales",
        title="Daily sales",
        basis="Approved invoices by invoice date, less approved returns by return date.",
        columns=[
            Column("date", "Date", "date"),
            Column("invoices", "Invoices", "int"),
            Column("eggs_sold", "Eggs sold", "int"),
            Column("eggs_returned", "Eggs returned", "int"),
            Column("gross", "Sales before discount", "money"),
            Column("discount", "Discount", "money"),
            Column("returns", "Returns", "money"),
            Column("net", "Net sales", "money"),
        ],
        rows=rows,
        totals=totals,
        period=span,
    )


def eggs_by_category(span: Range) -> Report:
    """FR-RP3: one row per item (egg grade or Feed), quantities as Boxes / Trays / Eggs."""
    amounts = {
        r["item_id"]: r["amount"]
        for r in InvoiceLine.objects.filter(
            invoice__status=Status.APPROVED, invoice__doc_date__range=span
        )
        .values("item_id")
        .order_by()
        .annotate(amount=Sum("amount"))
    }
    sold = _eggs_by("line__item_id", span)
    returned = _returned_by("line__item_id", span)
    rows = []
    for item in Item.objects.order_by("kind", "name"):
        if item.pk not in sold:
            continue
        units = sold[item.pk]
        is_egg = item.kind == Item.Kind.EGG
        boxes, trays, loose = split_eggs(units) if is_egg else (None, None, None)
        rows.append(
            {
                "item": item.name,
                "kind": "Eggs" if is_egg else "Feed (Bags)",
                "boxes": boxes,
                "trays": trays,
                "eggs": loose,
                "units": units,
                "amount": amounts.get(item.pk, ZERO),
                "returned_units": returned.get(item.pk, 0),
            }
        )
    totals = {"item": TOTAL, "amount": _sum(rows, "amount", True)}
    egg_rows = [r for r in rows if r["kind"] == "Eggs"]
    egg_units = sum(r["units"] for r in egg_rows)
    totals["boxes"], totals["trays"], totals["eggs"] = split_eggs(egg_units)
    totals["units"] = egg_units
    totals["returned_units"] = sum(r["returned_units"] for r in egg_rows)
    return Report(
        key="eggs-by-category",
        title="Eggs by category",
        basis="Approved invoice lines by invoice date, before discount. Totals count eggs only.",
        columns=[
            Column("item", "Item"),
            Column("kind", "Kind"),
            Column("boxes", "Boxes", "int"),
            Column("trays", "Trays", "int"),
            Column("eggs", "Eggs", "int"),
            Column("units", "Total eggs / Bags", "int"),
            Column("amount", "Amount", "money"),
            Column("returned_units", "Returned (eggs / Bags)", "int"),
        ],
        rows=rows,
        totals=totals,
        period=span,
    )


def average_rate(span: Range) -> Report:
    """FR-RP13: line value per 360 eggs before discounts, overall and per egg item."""
    eggs = _eggs_by("line__item_id", span, Item.Kind.EGG)
    amounts = {
        r["item_id"]: r["amount"]
        for r in InvoiceLine.objects.filter(
            invoice__status=Status.APPROVED,
            invoice__doc_date__range=span,
            item__kind=Item.Kind.EGG,
        )
        .values("item_id")
        .order_by()
        .annotate(amount=Sum("amount"))
    }
    rows = []
    for item in Item.objects.filter(kind=Item.Kind.EGG).order_by("name"):
        if not eggs.get(item.pk):
            continue
        n, amt = eggs[item.pk], amounts.get(item.pk, ZERO)
        rows.append(
            {
                "item": item.name,
                "eggs": n,
                "boxes": Decimal(n) / BOX,
                "amount": amt,
                "rate": rate_per_box(amt, n),
            }
        )
    all_eggs = sum(r["eggs"] for r in rows)
    all_amt = sum((r["amount"] for r in rows), ZERO)
    for r in rows:
        r["boxes"] = r["boxes"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    totals = {
        "item": "All egg items",
        "eggs": all_eggs,
        "boxes": (Decimal(all_eggs) / BOX).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        "amount": all_amt,
        "rate": rate_per_box(all_amt, all_eggs),
    }
    return Report(
        key="average-rate",
        title="Average rate per Box",
        basis="Approved invoice lines, before discount, per 360 eggs. Feed is not included.",
        columns=[
            Column("item", "Item"),
            Column("eggs", "Eggs", "int"),
            Column("boxes", "Boxes", "money"),
            Column("amount", "Value", "money"),
            Column("rate", "Average rate per Box", "rate"),
        ],
        rows=rows,
        totals=totals,
        period=span,
    )


def sales_by_customer(span: Range) -> Report:
    people: dict[int, dict[str, Any]] = defaultdict(
        lambda: {
            "invoices": 0,
            "eggs_sold": 0,
            "eggs_returned": 0,
            "gross": ZERO,
            "discount": ZERO,
            "returns": ZERO,
        }
    )
    for r in (
        _invoices(span)
        .values("customer_id")
        .order_by()
        .annotate(n=Sum(Value(1)), gross=Sum("lines_total"), disc=Sum("discount"))
    ):
        p = people[r["customer_id"]]
        p["invoices"], p["gross"], p["discount"] = r["n"], r["gross"], r["disc"]
    for cid, n in _eggs_by("line__invoice__customer_id", span, Item.Kind.EGG).items():
        people[cid]["eggs_sold"] = n
    for r in _returns(span).values("customer_id").order_by().annotate(total=Sum("amount")):
        people[r["customer_id"]]["returns"] = r["total"]
    for cid, n in _returned_by("line__sales_return__customer_id", span, Item.Kind.EGG).items():
        people[cid]["eggs_returned"] = n
    names = {c.pk: c.name for c in Customer.objects.filter(pk__in=list(people))}
    rows = []
    for cid, p in people.items():
        rows.append(
            {
                "customer": names.get(cid, f"#{cid}"),
                **p,
                "net": p["gross"] - p["discount"] - p["returns"],
            }
        )
    rows.sort(key=lambda r: (-r["net"], r["customer"]))
    totals = {k: _sum(rows, k, k in MONEY) for k in (*COUNTS, *sorted(MONEY))}
    totals["customer"] = TOTAL
    return Report(
        key="sales-by-customer",
        title="Sales by customer",
        basis="Approved invoices by invoice date, net of approved returns by return date.",
        columns=[
            Column("customer", "Customer"),
            Column("invoices", "Invoices", "int"),
            Column("eggs_sold", "Eggs sold", "int"),
            Column("eggs_returned", "Eggs returned", "int"),
            Column("gross", "Sales before discount", "money"),
            Column("discount", "Discount", "money"),
            Column("returns", "Returns", "money"),
            Column("net", "Net sales", "money"),
        ],
        rows=rows,
        totals=totals,
        period=span,
    )


def payments_received(span: Range, group: str) -> Report:
    """FR-RP8: money received, by customer or by the account it went into. Refunds paid back
    are shown beside it so the net is visible."""
    by = "customer" if group == "customer" else "financial_account"
    rows_by: dict[int, dict[str, Any]] = defaultdict(
        lambda: {"count": 0, "received": ZERO, "refunds": ZERO}
    )
    pay = Payment.objects.filter(status=Status.APPROVED, doc_date__range=span)
    for r in pay.values(f"{by}_id").order_by().annotate(n=Sum(Value(1)), total=Sum("amount")):
        rows_by[r[f"{by}_id"]]["count"] = r["n"]
        rows_by[r[f"{by}_id"]]["received"] = r["total"]
    ref = CustomerRefund.objects.filter(status=Status.APPROVED, doc_date__range=span)
    for r in ref.values(f"{by}_id").order_by().annotate(total=Sum("amount")):
        rows_by[r[f"{by}_id"]]["refunds"] = r["total"]
    if by == "customer":
        names = {c.pk: c.name for c in Customer.objects.filter(pk__in=list(rows_by))}
    else:
        from apps.cash.models import FinancialAccount

        names = {a.pk: a.name for a in FinancialAccount.objects.filter(pk__in=list(rows_by))}
    rows = [
        {"name": names.get(k, f"#{k}"), **v, "net": v["received"] - v["refunds"]}
        for k, v in rows_by.items()
    ]
    rows.sort(key=lambda r: (-r["net"], r["name"]))
    totals = {k: _sum(rows, k, k != "count") for k in ("count", "received", "refunds", "net")}
    totals["name"] = TOTAL
    return Report(
        key=f"payments-by-{group}",
        title="Payments received by " + ("customer" if by == "customer" else "account"),
        basis="Approved customer payments and approved customer refunds by their dates.",
        columns=[
            Column("name", "Customer" if by == "customer" else "Received into"),
            Column("count", "Payments", "int"),
            Column("received", "Received", "money"),
            Column("refunds", "Refunded", "money"),
            Column("net", "Net", "money"),
        ],
        rows=rows,
        totals=totals,
        period=span,
    )
