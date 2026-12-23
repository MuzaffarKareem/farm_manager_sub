"""Payables as FIFO sees them (FR-V8) and vendor balances (FR-V1). Read-only; nothing stored."""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from django.db.models import Sum

from apps.approvals.models import Status
from apps.ledger.models import JournalLine
from apps.payments.fifo import Allocation, Debit, Receipt, allocate

from .models import PurchaseBill, VendorCreditNote, VendorOpeningBalance, VendorPayment

APPROVED = Status.APPROVED


def vendor_balance(vendor_id: int) -> Decimal:
    """What the farm owes the vendor: credits less debits on 2100 lines. Negative: an advance."""
    t = JournalLine.objects.filter(vendor_id=vendor_id, account__code="2100").aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (t["c"] or Decimal("0.00")) - (t["d"] or Decimal("0.00"))


def vendor_allocation(
    vendor_id: int, extra: Receipt | None = None, as_of: datetime.date | None = None
) -> Allocation:
    """FIFO state of one vendor from approved documents: bills and opening balances are the
    debts; payments and credit notes settle the oldest first. ``as_of`` leaves out what is
    dated after it."""

    def upto(qs: Any) -> Any:
        return qs if as_of is None else qs.filter(doc_date__lte=as_of)

    debts = [
        Debit(f"BILL{b.pk}", b.doc_date, False, b.net_total)
        for b in upto(PurchaseBill.objects.filter(vendor_id=vendor_id, status=APPROVED))
    ] + [
        Debit(f"VOB{o.pk}", o.doc_date, True, o.amount)
        for o in upto(VendorOpeningBalance.objects.filter(vendor_id=vendor_id, status=APPROVED))
    ]
    receipts = [
        Receipt(f"VPAY{p.pk}", p.doc_date, p.amount)
        for p in upto(VendorPayment.objects.filter(vendor_id=vendor_id, status=APPROVED))
    ]
    receipts += _credit_notes(vendor_id, as_of)
    if extra is not None:
        receipts.append(extra)
    return allocate(debts, receipts)


def _credit_notes(vendor_id: int, as_of: datetime.date | None = None) -> list[Receipt]:
    qs = VendorCreditNote.objects.filter(vendor_id=vendor_id, status=APPROVED)
    if as_of is not None:
        qs = qs.filter(doc_date__lte=as_of)
    return [Receipt(f"VCN{n.pk}", n.doc_date, n.amount) for n in qs]


def bill_settlement(vendor_ids: Iterable[int]) -> dict[int, dict[str, object]]:
    """{bill id: {paid, due, paid_status}} for every approved bill of these vendors."""
    out: dict[int, dict[str, object]] = {}
    for vid in set(vendor_ids):
        for s in vendor_allocation(vid).debits:
            if s.key.startswith("BILL"):
                out[int(s.key[4:])] = {"paid": s.paid, "due": s.due, "paid_status": s.status}
    return out


def vendor_advance(vendor_id: int) -> Decimal:
    """Money paid beyond everything owed (FR-V1)."""
    return vendor_allocation(vendor_id).credit


def vendor_statement(vendor_id: int, start: Any, end: Any) -> dict[str, object]:
    """Opening, every 2100 line of the vendor (bills, payments, credit notes, opening balances
    and their reversals) with a running balance, and the closing balance (FR-V9). Credit
    positive: what the farm owes the vendor."""
    from django.db.models import Q

    from apps.ledger.selectors import _statement

    return _statement(Q(vendor_id=vendor_id, account__code="2100"), start, end, sign=-1)
