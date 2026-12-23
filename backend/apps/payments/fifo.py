"""FIFO settlement, computed and never stored (FR-P2, FR-S8, FR-C3).

Pure functions: no database. Debits are approved invoices and opening balances; receipts are
approved payments. Receipts, taken oldest first, settle the oldest debit that still owes
something; what is left over is customer credit. A reversed document simply stops being passed
in, so statuses recompute. ``direct_credit`` is for amounts tied to one invoice (returns, M5).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from decimal import Decimal

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class Debit:
    key: str
    date: datetime.date
    is_opening: bool  # an opening balance sorts before invoices of the same day
    amount: Decimal
    direct_credit: Decimal = ZERO


@dataclass(frozen=True)
class Receipt:
    key: str
    date: datetime.date
    amount: Decimal


@dataclass
class DebitState:
    key: str
    amount: Decimal
    paid: Decimal
    due: Decimal
    status: str  # unpaid | partly_paid | paid
    date: datetime.date | None = None  # the debit's own date (for aging)


@dataclass
class ReceiptState:
    key: str
    applied: list[tuple[str, Decimal]] = field(default_factory=list)
    to_credit: Decimal = ZERO


@dataclass
class Allocation:
    debits: list[DebitState]  # oldest first
    receipts: list[ReceiptState]  # oldest first
    credit: Decimal  # money received beyond everything owed


def _debit_order(d: Debit) -> tuple[datetime.date, int, str]:
    # key is "<prefix><id>"; compare ids numerically where possible so d9 < d10
    digits = "".join(ch for ch in d.key if ch.isdigit())
    return (d.date, 0 if d.is_opening else 1, digits.zfill(12) if digits else d.key)


def allocate(debits: list[Debit], receipts: list[Receipt]) -> Allocation:
    ordered = sorted(debits, key=_debit_order)
    states = [
        DebitState(
            d.key,
            d.amount,
            min(d.direct_credit, d.amount),
            d.amount - min(d.direct_credit, d.amount),
            "",
            d.date,
        )
        for d in ordered
    ]
    out_receipts: list[ReceiptState] = []
    cursor = 0
    for r in sorted(
        receipts, key=lambda x: (x.date, "".join(c for c in x.key if c.isdigit()).zfill(12))
    ):
        left = r.amount
        rs = ReceiptState(r.key)
        while left > 0 and cursor < len(states):
            s = states[cursor]
            if s.due == 0:
                cursor += 1
                continue
            take = min(left, s.due)
            s.paid += take
            s.due -= take
            left -= take
            rs.applied.append((s.key, take))
        rs.to_credit = left
        out_receipts.append(rs)
    for s in states:
        s.status = "paid" if s.due == 0 else "unpaid" if s.paid == 0 else "partly_paid"
    return Allocation(states, out_receipts, sum((r.to_credit for r in out_receipts), ZERO))
