from __future__ import annotations

import datetime
from decimal import Decimal

from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce

from .models import Account


def trial_balance(as_of: datetime.date) -> list[tuple[str, Decimal]]:
    """(account code, debit minus credit) for every account, up to and including ``as_of``.

    The balances of one farm always sum to zero. Reads only the current farm.
    """
    zero = Value(Decimal("0.00"), output_field=DecimalField(max_digits=14, decimal_places=2))
    in_range = Q(lines__entry__date__lte=as_of)
    rows = Account.objects.annotate(
        debit_total=Coalesce(Sum("lines__debit", filter=in_range), zero),
        credit_total=Coalesce(Sum("lines__credit", filter=in_range), zero),
    ).order_by("code")
    return [(a.code, a.debit_total - a.credit_total) for a in rows]


def customer_balance(customer_id: int) -> Decimal:
    """What the customer owes: the sum of their lines on 1200 (debit minus credit)."""
    from .models import JournalLine

    totals = JournalLine.objects.filter(customer_id=customer_id).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (totals["d"] or Decimal("0.00")) - (totals["c"] or Decimal("0.00"))


def financial_account_balance(financial_account_id: int) -> Decimal:
    """Money held: debit minus credit on the account's lines (always sums to 1010 + 1020)."""
    from .models import JournalLine

    totals = JournalLine.objects.filter(financial_account_id=financial_account_id).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (totals["d"] or Decimal("0.00")) - (totals["c"] or Decimal("0.00"))


def _statement(
    filters: Q, start: datetime.date | None, end: datetime.date | None, *, sign: int = 1
) -> dict[str, object]:
    """Opening balance at ``start``, each matching line in the period with a running balance and
    the closing balance. ``sign`` -1 shows credit-normal balances (what is owed TO someone)."""
    from .models import JournalLine

    zero = Decimal("0.00")
    base = JournalLine.objects.filter(filters)
    opening = zero
    if start is not None:
        before = base.filter(entry__date__lt=start).aggregate(d=Sum("debit"), c=Sum("credit"))
        opening = sign * ((before["d"] or zero) - (before["c"] or zero))
    in_period = base.select_related("entry", "account")
    if start is not None:
        in_period = in_period.filter(entry__date__gte=start)
    if end is not None:
        in_period = in_period.filter(entry__date__lte=end)
    running = opening
    rows: list[dict[str, object]] = []
    for line in in_period.order_by("entry__date", "entry_id", "id"):
        running += sign * (line.debit - line.credit)
        rows.append(
            {
                "date": line.entry.date.isoformat(),
                "entry": line.entry.number,
                "account": line.account.code,
                "document": line.entry.memo,
                "source_type": line.entry.source_type,
                "is_reversal": line.entry.reverses_id is not None,
                "debit": f"{line.debit:.2f}",
                "credit": f"{line.credit:.2f}",
                "balance": f"{running:.2f}",
            }
        )
    return {"opening": f"{opening:.2f}", "rows": rows, "closing": f"{running:.2f}"}


def customer_statement(
    customer_id: int, start: datetime.date | None, end: datetime.date | None
) -> dict[str, object]:
    """Customer statement (FR-C4): what the customer owes, debit positive."""
    return _statement(Q(customer_id=customer_id), start, end)


def financial_account_statement(
    account_id: int, start: datetime.date | None, end: datetime.date | None
) -> dict[str, object]:
    """Money in (debit) and out (credit) of one cash, bank or custody account (FR-K1)."""
    return _statement(Q(financial_account_id=account_id), start, end)


def partner_statement(
    partner_id: int, balance: str, start: datetime.date | None, end: datetime.date | None
) -> dict[str, object]:
    """One of a partner's three balances, kept apart (FR-PT2): custody 1300, payable 2200,
    profit 3100. Payable and profit run credit-positive (what the farm owes the partner)."""
    codes = {"custody": ("1300", 1), "payable": ("2200", -1), "profit": ("3100", -1)}
    if balance not in codes:
        raise ValueError("balance must be custody, payable or profit")
    code, sign = codes[balance]
    return _statement(Q(partner_id=partner_id, account__code=code), start, end, sign=sign)
