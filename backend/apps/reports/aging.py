"""Receivables aging (FR-RP4) and payables by age (FR-V9).

Each customer's (vendor's) approved documents up to the date go through the same FIFO as the
rest of the system. What is still unpaid is put in a bucket by how old its debt is, counted from
the invoice (bill, opening balance) date. Money received (paid) beyond everything owed is shown
as credit (advance), not subtracted from a bucket, so the buckets always add up to the total due.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from apps.masters.models import Customer
from apps.masters.selectors import over_limit
from apps.payments import selectors as receivables
from apps.payments.fifo import Allocation
from apps.purchases import selectors as payables
from apps.purchases.models import Vendor

from .report import ZERO, Column, Report

BUCKETS = ("0-30", "31-60", "61-90", "90+")


def bucket(age_days: int) -> int:
    return 0 if age_days <= 30 else 1 if age_days <= 60 else 2 if age_days <= 90 else 3


def _spread(allocation: Allocation, as_of: datetime.date) -> list[Decimal]:
    out = [ZERO] * 4
    for state in allocation.debits:
        if state.due > 0 and state.date is not None:
            out[bucket((as_of - state.date).days)] += state.due
    return out


def _row(name: str, allocation: Allocation, as_of: datetime.date) -> dict[str, Any]:
    spread = _spread(allocation, as_of)
    due = sum(spread, ZERO)
    return {
        "name": name,
        "b1": spread[0],
        "b2": spread[1],
        "b3": spread[2],
        "b4": spread[3],
        "due": due,
        "credit": allocation.credit,
    }


def _columns(first: str, credit_label: str) -> list[Column]:
    return [
        Column("name", first),
        Column("b1", "0-30 days", "money"),
        Column("b2", "31-60 days", "money"),
        Column("b3", "61-90 days", "money"),
        Column("b4", "Over 90 days", "money"),
        Column("due", "Total due", "money"),
        Column("credit", credit_label, "money"),
    ]


def _totals(rows: list[dict[str, Any]], *extra: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        k: sum((r[k] for r in rows), ZERO) for k in ("b1", "b2", "b3", "b4", "due", "credit")
    }
    out["name"] = "Total"
    return out


def receivables_aging(as_of: datetime.date) -> Report:
    rows: list[dict[str, Any]] = []
    for c in Customer.objects.order_by("name"):
        row = _row(c.name, receivables.customer_allocation(c.pk, as_of=as_of), as_of)
        if row["due"] == 0 and row["credit"] == 0:
            continue
        net = row["due"] - row["credit"]
        row["limit"] = c.credit_limit
        row["status"] = "Over limit" if over_limit(c, net) else ""
        row["_flag"] = bool(row["status"])
        rows.append(row)
    rows.sort(key=lambda r: (-r["due"], r["name"]))
    return Report(
        key="receivables-aging",
        title="Receivables aging",
        basis=(
            "Unpaid part of each invoice and opening balance after FIFO, aged from its own date. "
            "Credit is money received beyond what is owed."
        ),
        columns=[
            *_columns("Customer", "Credit held"),
            Column("limit", "Credit limit", "money"),
            Column("status", "Status"),
        ],
        rows=rows,
        totals=_totals(rows),
        as_of=as_of,
    )


def payables_aging(as_of: datetime.date) -> Report:
    rows: list[dict[str, Any]] = []
    for v in Vendor.objects.order_by("name"):
        row = _row(v.name, payables.vendor_allocation(v.pk, as_of=as_of), as_of)
        if row["due"] == 0 and row["credit"] == 0:
            continue
        rows.append(row)
    rows.sort(key=lambda r: (-r["due"], r["name"]))
    return Report(
        key="payables-aging",
        title="Payables by age",
        basis=(
            "Unpaid part of each bill and opening balance after FIFO, aged from its own date. "
            "Advance is money paid beyond what is owed."
        ),
        columns=_columns("Vendor", "Advance paid"),
        rows=rows,
        totals=_totals(rows),
        as_of=as_of,
    )
