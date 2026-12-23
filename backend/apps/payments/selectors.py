"""Receivables as FIFO sees them (FR-P2, FR-S8, FR-C3). Read-only; nothing here is stored."""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from apps.approvals.models import Status
from apps.sales.models import CustomerOpeningBalance, Invoice

from .fifo import Allocation, Debit, Receipt, allocate
from .models import CustomerRefund, Payment

APPROVED = Status.APPROVED


def customer_allocation(
    customer_id: int, extra: Receipt | None = None, as_of: datetime.date | None = None
) -> Allocation:
    """FIFO state of one customer from their approved documents (plus an optional what-if).
    ``as_of`` leaves out everything dated after it (for reports on a past date)."""

    def upto(qs: Any) -> Any:
        return qs if as_of is None else qs.filter(doc_date__lte=as_of)

    returned = _returned_by_invoice(customer_id, as_of)
    debits = [
        Debit(f"INV{i.pk}", i.doc_date, False, i.net_total, returned.get(i.pk, Decimal("0.00")))
        for i in upto(Invoice.objects.filter(customer_id=customer_id, status=APPROVED))
    ] + [
        Debit(f"OB{o.pk}", o.doc_date, True, o.amount)
        for o in upto(
            CustomerOpeningBalance.objects.filter(customer_id=customer_id, status=APPROVED)
        )
    ]
    # A refund gives credit back: it is a debt like any other, so the credit it takes comes out
    # of what the customer's receipts left over, and every status stays consistent.
    debits += [
        Debit(f"RFD{r.pk}", r.doc_date, False, r.amount)
        for r in upto(CustomerRefund.objects.filter(customer_id=customer_id, status=APPROVED))
    ]
    receipts = [
        Receipt(f"PAY{p.pk}", p.doc_date, p.amount)
        for p in upto(Payment.objects.filter(customer_id=customer_id, status=APPROVED))
    ]
    if extra is not None:
        receipts.append(extra)
    return allocate(debits, receipts)


def _returned_by_invoice(
    customer_id: int, as_of: datetime.date | None = None
) -> dict[int, Decimal]:
    """Approved returns credited to their own invoice first (FR-R3)."""
    from django.db.models import Sum

    from apps.returns.models import SalesReturn

    qs = SalesReturn.objects.filter(customer_id=customer_id, status=APPROVED)
    if as_of is not None:
        qs = qs.filter(doc_date__lte=as_of)
    rows = qs.values("invoice_id").annotate(total=Sum("amount"))
    return {r["invoice_id"]: r["total"] for r in rows}


def invoice_settlement(customer_ids: Iterable[int]) -> dict[int, dict[str, object]]:
    """{invoice id: {paid, due, paid_status}} for every approved invoice of these customers."""
    out: dict[int, dict[str, object]] = {}
    for cid in set(customer_ids):
        for s in customer_allocation(cid).debits:
            if s.key.startswith("INV"):
                out[int(s.key[3:])] = {"paid": s.paid, "due": s.due, "paid_status": s.status}
    return out


def customer_credit(customer_id: int) -> Decimal:
    return customer_allocation(customer_id).credit


def preview_payment(customer_id: int, amount: Decimal) -> dict[str, object]:
    """What a payment of ``amount`` received today would settle (FR-P4)."""
    import datetime

    probe = Receipt("PREVIEW", datetime.date.max, amount)
    result = customer_allocation(customer_id, probe)
    mine = next(r for r in result.receipts if r.key == "PREVIEW")
    names = {f"INV{i.pk}": i.number for i in Invoice.objects.filter(customer_id=customer_id)}
    names.update(
        {
            f"OB{o.pk}": o.number
            for o in CustomerOpeningBalance.objects.filter(customer_id=customer_id)
        }
    )
    due_after = {s.key: s for s in result.debits}
    return {
        "settles": [
            {
                "number": names.get(key, key),
                "applied": f"{applied:.2f}",
                "due_after": f"{due_after[key].due:.2f}",
                "status_after": due_after[key].status,
            }
            for key, applied in mine.applied
        ],
        "becomes_credit": f"{mine.to_credit:.2f}",
    }
