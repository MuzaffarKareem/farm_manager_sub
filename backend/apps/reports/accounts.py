"""Partner balances, expense detail and the monthly summary (FR-RP8)."""

from __future__ import annotations

import datetime
from collections import defaultdict
from decimal import Decimal
from typing import Any

from django.db.models import Count, Sum
from django.db.models.functions import TruncMonth

from apps.approvals.models import Status
from apps.expenses.models import Expense, ExpenseHead
from apps.ledger.models import JournalLine
from apps.partners.models import Partner
from apps.payments.models import Payment
from apps.returns.models import SalesReturn
from apps.sales.models import Invoice

from .live import live
from .report import ZERO, Column, Report, ReportError, Section

MAX_MONTHS = 60


def partner_rows(as_of: datetime.date) -> list[dict[str, Any]]:
    """Each partner's three balances, kept apart (rule 9): custody 1300, owed to the partner
    2200, profit and drawings 3100 (credit positive: profit not yet drawn)."""
    kind = {"1300": "custody", "2200": "owed", "3100": "profit"}
    per: dict[int, dict[str, Decimal]] = defaultdict(
        lambda: {"custody": ZERO, "owed": ZERO, "profit": ZERO}
    )
    q = (
        JournalLine.objects.filter(
            partner__isnull=False, entry__date__lte=as_of, account__code__in=list(kind)
        )
        .values("partner_id", "account__code")
        .order_by()
        .annotate(d=Sum("debit"), c=Sum("credit"))
    )
    for r in q:
        name = kind[r["account__code"]]
        per[r["partner_id"]][name] = (r["d"] - r["c"]) if name == "custody" else (r["c"] - r["d"])
    names = {p.pk: p.name for p in Partner.objects.all()}
    return [{"partner": names.get(pid, f"#{pid}"), **v} for pid, v in sorted(per.items())]


def partner_balances(as_of: datetime.date) -> Report:
    rows = partner_rows(as_of)
    totals = {k: sum((r[k] for r in rows), ZERO) for k in ("custody", "owed", "profit")}
    totals["partner"] = "Total"
    return Report(
        key="partner-balances",
        title="Partner balances",
        basis="Journal lines of each partner up to the date; the three balances are kept apart.",
        columns=[
            Column("partner", "Partner"),
            Column("custody", "Money held for farm", "money"),
            Column("owed", "Farm owes partner", "money"),
            Column("profit", "Profit not yet drawn", "money"),
        ],
        rows=rows,
        totals=totals,
        as_of=as_of,
    )


def expense_detail(span: tuple[datetime.date, datetime.date], head_id: Any = None) -> Report:
    qs = live(Expense.objects, as_of=span[1]).filter(doc_date__gte=span[0])
    if head_id not in (None, ""):
        try:
            head = ExpenseHead.objects.filter(pk=int(head_id)).first()
        except (TypeError, ValueError):
            head = None
        if head is None:
            raise ReportError("Unknown expense head")
        qs = qs.filter(head=head)
    qs = qs.select_related("head", "financial_account", "paid_by_partner").order_by(
        "doc_date", "number"
    )
    rows: list[dict[str, Any]] = []
    by_head: dict[str, list[Decimal]] = defaultdict(list)
    for e in qs:
        paid_from = (
            f"Paid by {e.paid_by_partner.name}"
            if e.paid_by_partner
            else e.financial_account.name
            if e.financial_account
            else ""
        )
        rows.append(
            {
                "date": e.doc_date,
                "number": e.number,
                "head": e.head.name,
                "paid_from": paid_from,
                "memo": e.memo,
                "amount": e.amount,
            }
        )
        by_head[e.head.name].append(e.amount)
    total = sum((r["amount"] for r in rows), ZERO)
    summary = [
        {"head": h, "count": len(v), "amount": sum(v, ZERO)} for h, v in sorted(by_head.items())
    ]
    return Report(
        key="expense-detail",
        title="Expense detail",
        basis="Approved expenses by date. Reimbursements to partners are not expenses.",
        columns=[
            Column("date", "Date", "date"),
            Column("number", "Number"),
            Column("head", "Head"),
            Column("paid_from", "Paid from"),
            Column("memo", "Note"),
            Column("amount", "Amount", "money"),
        ],
        rows=rows,
        totals={"date": "Total", "amount": total},
        period=span,
        sections=[
            Section(
                "By head",
                [
                    Column("head", "Head"),
                    Column("count", "Entries", "int"),
                    Column("amount", "Amount", "money"),
                ],
                summary,
                {"head": "Total", "count": len(rows), "amount": total},
            )
        ],
    )


def _months(start: datetime.date, end: datetime.date) -> list[datetime.date]:
    out, cur = [], start.replace(day=1)
    while cur <= end:
        out.append(cur)
        cur = (cur.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    return out


def monthly_summary(span: tuple[datetime.date, datetime.date]) -> Report:
    """Sales, collected, expenses and what is left, per calendar month of the period."""
    months = _months(*span)
    if len(months) > MAX_MONTHS:
        raise ReportError(f"Choose at most {MAX_MONTHS} months")
    first, last = months[0], span[1]
    per: dict[datetime.date, dict[str, Any]] = {
        m: {"invoices": 0, "sales": ZERO, "returns": ZERO, "collected": ZERO, "expenses": ZERO}
        for m in months
    }
    inv = (
        Invoice.objects.filter(status=Status.APPROVED, doc_date__range=(first, last))
        .annotate(m=TruncMonth("doc_date"))
        .values("m")
        .order_by()
        .annotate(n=Count("id"), net=Sum("net_total"))
    )
    for r in inv:
        per[r["m"]]["invoices"], per[r["m"]]["sales"] = r["n"], r["net"]
    for r in (
        SalesReturn.objects.filter(status=Status.APPROVED, doc_date__range=(first, last))
        .annotate(m=TruncMonth("doc_date"))
        .values("m")
        .order_by()
        .annotate(t=Sum("amount"))
    ):
        per[r["m"]]["returns"] = r["t"]
    for r in (
        Payment.objects.filter(status=Status.APPROVED, doc_date__range=(first, last))
        .annotate(m=TruncMonth("doc_date"))
        .values("m")
        .order_by()
        .annotate(t=Sum("amount"))
    ):
        per[r["m"]]["collected"] = r["t"]
    for r in (
        JournalLine.objects.filter(account__code__startswith="5", entry__date__range=(first, last))
        .annotate(m=TruncMonth("entry__date"))
        .values("m")
        .order_by()
        .annotate(d=Sum("debit"), c=Sum("credit"))
    ):
        per[r["m"]]["expenses"] = r["d"] - r["c"]
    rows = []
    for m in months:
        p = per[m]
        net = p["sales"] - p["returns"]
        rows.append(
            {
                "month": m.strftime("%Y-%m"),
                "invoices": p["invoices"],
                "sales": net,
                "collected": p["collected"],
                "expenses": p["expenses"],
                "left": net - p["expenses"],
            }
        )
    totals: dict[str, Any] = {
        k: sum((r[k] for r in rows), ZERO) for k in ("sales", "collected", "expenses", "left")
    }
    totals["month"], totals["invoices"] = "Total", sum(r["invoices"] for r in rows)
    return Report(
        key="monthly-summary",
        title="Monthly summary",
        basis=(
            "Sales: approved invoices less returns. Collected: approved payments. Expenses: the "
            "farm's expense accounts in the journal (bills and vendor discounts included, "
            "reimbursements never). Information only."
        ),
        columns=[
            Column("month", "Month"),
            Column("invoices", "Invoices", "int"),
            Column("sales", "Net sales", "money"),
            Column("collected", "Collected", "money"),
            Column("expenses", "Expenses", "money"),
            Column("left", "Sales less expenses", "money"),
        ],
        rows=rows,
        totals=totals,
        period=span,
    )
