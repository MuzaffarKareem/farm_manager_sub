"""Money reports: cash book (FR-RP5), trial balance (FR-RP7), money check (FR-RP11).

The cash book and trial balance read the journal. The money check is built from the
DOCUMENTS (opening balances, receipts, payments, ...) and compared with the journal's balance
of every account, so it checks the ledger against the paperwork rather than against itself.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from decimal import Decimal
from typing import Any

from django.db.models import Sum

from apps.cash.models import CashAdjustment, CashOpeningBalance, FinancialAccount, Transfer
from apps.expenses.models import Expense, MoneyIn, Reimbursement
from apps.ledger import selectors
from apps.ledger.models import Account, JournalLine
from apps.partners.models import Withdrawal
from apps.payments.models import CustomerRefund, Payment
from apps.purchases.models import VendorPayment

from .live import live
from .report import ZERO, Column, Report, ReportError, Section


def cash_book(account_id: Any, span: tuple[datetime.date, datetime.date]) -> Report:
    """FR-RP5: one account's money in and out with a running balance."""
    try:
        account = FinancialAccount.objects.filter(pk=int(account_id)).first()
    except (TypeError, ValueError):
        account = None
    if account is None:
        raise ReportError("Choose a Farm Cash, bank or custody account")
    start, end = span
    st = selectors.financial_account_statement(account.pk, start, end)
    opening, closing = Decimal(str(st["opening"])), Decimal(str(st["closing"]))
    rows: list[dict[str, Any]] = [
        {
            "date": start,
            "entry": "",
            "document": "Opening balance",
            "received": None,
            "paid_out": None,
            "balance": opening,
        }
    ]
    received = paid = ZERO
    for r in st["rows"]:  # type: ignore[attr-defined]
        d, c = Decimal(r["debit"]), Decimal(r["credit"])
        received += d
        paid += c
        text = r["document"] + (" (reversal)" if r["is_reversal"] else "")
        rows.append(
            {
                "date": r["date"],
                "entry": r["entry"],
                "document": text,
                "received": d or None,
                "paid_out": c or None,
                "balance": Decimal(r["balance"]),
            }
        )
    return Report(
        key="cash-book",
        title=f"Cash book: {account.name}",
        basis="Every journal line of this account, in date order, reversals included.",
        columns=[
            Column("date", "Date", "date"),
            Column("entry", "Entry"),
            Column("document", "Document"),
            Column("received", "Money in", "money"),
            Column("paid_out", "Money out", "money"),
            Column("balance", "Balance", "money"),
        ],
        rows=rows,
        totals={"date": "Total", "received": received, "paid_out": paid, "balance": closing},
        period=span,
        extra={"account": {"id": account.pk, "name": account.name, "kind": account.kind}},
    )


def trial_balance(as_of: datetime.date) -> Report:
    """FR-RP7: debit and credit side per account; it must balance."""
    names = {a.code: a.name for a in Account.objects.all()}
    rows: list[dict[str, Any]] = []
    for code, balance in selectors.trial_balance(as_of):
        if balance == 0:
            continue
        rows.append(
            {
                "code": code,
                "name": names.get(code, ""),
                "debit": balance if balance > 0 else ZERO,
                "credit": -balance if balance < 0 else ZERO,
            }
        )
    debit = sum((r["debit"] for r in rows), ZERO)
    credit = sum((r["credit"] for r in rows), ZERO)
    return Report(
        key="trial-balance",
        title="Trial balance",
        basis="Journal lines up to the date summed per account; nil accounts left out.",
        columns=[
            Column("code", "Code"),
            Column("name", "Account"),
            Column("debit", "Debit", "money"),
            Column("credit", "Credit", "money"),
        ],
        rows=rows,
        totals={"code": "Total", "debit": debit, "credit": credit},
        as_of=as_of,
        extra={"balanced": debit == credit, "difference": f"{debit - credit:.2f}"},
    )


def _per_account(qs: Any, field: str, as_of: datetime.date) -> dict[int, Decimal]:
    rows = live(qs, as_of=as_of).values(field).order_by().annotate(total=Sum("amount"))
    return {r[field]: r["total"] for r in rows}


# (label, doc types for the screen's drill-down, sign, how to read it per account)
def _components(as_of: datetime.date) -> list[tuple[str, str, int, dict[int, Decimal]]]:
    adj = CashAdjustment.objects
    return [
        (
            "Money at the start (opening balances)",
            "COB",
            1,
            _per_account(CashOpeningBalance.objects, "financial_account_id", as_of),
        ),
        (
            "Collected from customers",
            "PAY",
            1,
            _per_account(Payment.objects, "financial_account_id", as_of),
        ),
        ("Other money in", "MIN", 1, _per_account(MoneyIn.objects, "financial_account_id", as_of)),
        ("Transfers in", "TRF", 1, _per_account(Transfer.objects, "to_account_id", as_of)),
        (
            "Cash counted over",
            "ADJ",
            1,
            _per_account(
                adj.filter(direction=CashAdjustment.Direction.OVER), "financial_account_id", as_of
            ),
        ),
        ("Transfers out", "TRF", -1, _per_account(Transfer.objects, "from_account_id", as_of)),
        (
            "Cash counted short",
            "ADJ",
            -1,
            _per_account(
                adj.filter(direction=CashAdjustment.Direction.SHORT), "financial_account_id", as_of
            ),
        ),
        (
            "Paid to vendors",
            "VPAY",
            -1,
            _per_account(VendorPayment.objects, "financial_account_id", as_of),
        ),
        (
            "Paid for expenses",
            "EXP",
            -1,
            _per_account(
                Expense.objects.filter(financial_account__isnull=False),
                "financial_account_id",
                as_of,
            ),
        ),
        (
            "Paid to partners (withdrawals)",
            "WDR",
            -1,
            _per_account(Withdrawal.objects, "financial_account_id", as_of),
        ),
        (
            "Paid to partners (reimbursements)",
            "RMB",
            -1,
            _per_account(Reimbursement.objects, "financial_account_id", as_of),
        ),
        (
            "Refunded to customers",
            "RFD",
            -1,
            _per_account(CustomerRefund.objects, "financial_account_id", as_of),
        ),
    ]


def money_check(as_of: datetime.date) -> Report:
    """FR-RP11. Money we should have (from the documents) against what each account holds."""
    accounts = list(FinancialAccount.objects.order_by("kind", "name"))
    parts = _components(as_of)
    holds: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for r in (
        JournalLine.objects.filter(financial_account__isnull=False, entry__date__lte=as_of)
        .values("financial_account_id")
        .order_by()
        .annotate(d=Sum("debit"), c=Sum("credit"))
    ):
        holds[r["financial_account_id"]] = r["d"] - r["c"]
    rows: list[dict[str, Any]] = []
    should_total = ZERO
    expected: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for label, drill, sign, per in parts:
        total = sum(per.values(), ZERO)
        for acc_id, value in per.items():
            expected[acc_id] += sign * value
        should_total += sign * total
        rows.append({"line": label, "amount": sign * total, "_drill": drill})
    held_total = sum((holds[a.pk] for a in accounts), ZERO)
    rows.append({"line": "Money we should have", "amount": should_total, "_strong": True})
    rows.append({"line": "Money the accounts hold", "amount": held_total, "_strong": True})
    difference = should_total - held_total
    rows.append({"line": "Difference (must be 0.00)", "amount": difference, "_strong": True})
    by_account = [
        {
            "account": a.name,
            "should": expected[a.pk],
            "holds": holds[a.pk],
            "difference": expected[a.pk] - holds[a.pk],
            "_account": a.pk,
        }
        for a in accounts
    ]
    tb = dict(selectors.trial_balance(as_of))
    owe = [
        {"line": "Customers owe us", "amount": tb.get("1200", ZERO)},
        {"line": "We owe vendors", "amount": -tb.get("2100", ZERO)},
    ]
    return Report(
        key="money-check",
        title="Money check",
        basis=(
            "Should-have is built from approved documents; holds is the journal balance of "
            "each account. Both up to the date."
        ),
        columns=[Column("line", "Line"), Column("amount", "Amount", "money")],
        rows=rows,
        as_of=as_of,
        sections=[
            Section(
                "By account",
                [
                    Column("account", "Account"),
                    Column("should", "Should have", "money"),
                    Column("holds", "Holds", "money"),
                    Column("difference", "Difference", "money"),
                ],
                by_account,
                {
                    "account": "Total",
                    "should": should_total,
                    "holds": held_total,
                    "difference": difference,
                },
            ),
            Section("Owed", [Column("line", "Balance"), Column("amount", "Amount", "money")], owe),
        ],
        extra={"ok": difference == 0, "difference": f"{difference:.2f}"},
    )
