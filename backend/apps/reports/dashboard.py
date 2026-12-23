"""The dashboard (FR-RP1): one request, every figure taken from the reports themselves, so a tile
can never disagree with the report behind it."""

from __future__ import annotations

import calendar
import datetime
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.db.models import Sum

from apps.approvals import registry
from apps.approvals.models import Status
from apps.cash.models import FinancialAccount
from apps.ledger.models import JournalLine

from . import aging, carryover, month, sales
from .periods import month_start, week_start
from .report import ZERO, ReportError, money

Span = tuple[datetime.date, datetime.date]
PERIODS = ("today", "week", "month", "last_month", "custom")
LATEST = 10
OLD_DAYS_BUCKETS = ("b3", "b4")  # customers owing more than 60 days


def resolve(period: str, today: datetime.date, start: Any, end: Any) -> Span:
    if period == "today":
        return today, today
    if period == "week":
        return week_start(today), today
    if period == "month":
        return month_start(today), today
    if period == "last_month":
        first = carryover.previous_month(today.replace(day=1))
        return first, carryover.month_range(first)[1]
    if period == "custom":
        if start is None or end is None:
            raise ReportError("Custom needs from and to")
        if end < start:
            raise ReportError("To must not be before From")
        return start, end
    raise ReportError("period must be one of: " + ", ".join(PERIODS))


def _months_back(day: datetime.date, n: int = 1) -> datetime.date:
    y, m = divmod(day.year * 12 + day.month - 1 - n, 12)
    return datetime.date(y, m + 1, min(day.day, calendar.monthrange(y, m + 1)[1]))


def same_days_last_month(span: Span) -> Span:
    """The same calendar days one month earlier (a day that does not exist moves to the last)."""
    return _months_back(span[0]), _months_back(span[1])


def _change(now: Decimal, before: Decimal) -> str | None:
    """Percent change, one decimal; blank when last month had nothing to compare with."""
    if before == 0:
        return None
    pct = ((now - before) / abs(before) * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{pct:.1f}"


def _daily_expenses(span: Span) -> dict[datetime.date, Decimal]:
    out: dict[datetime.date, Decimal] = defaultdict(lambda: ZERO)
    q = (
        JournalLine.objects.filter(account__code__startswith="5", entry__date__range=span)
        .values("entry__date")
        .order_by()
        .annotate(d=Sum("debit"), c=Sum("credit"))
    )
    for r in q:
        out[r["entry__date"]] = r["d"] - r["c"]
    return out


def _days(span: Span) -> list[datetime.date]:
    return [span[0] + datetime.timedelta(days=i) for i in range((span[1] - span[0]).days + 1)]


def _totals(span: Span) -> dict[str, Decimal]:
    net = sales.daily_sales(span).totals["net"]  # type: ignore[index]
    got = sales.payments_received(span, "customer").totals["received"]  # type: ignore[index]
    return {
        "sales": net,
        "collected": got,
        "expenses": carryover.expenses_net(*span),
    }


def _tile(now: Decimal, before: Decimal) -> dict[str, Any]:
    return {
        "value": money(now),
        "last_month": money(before),
        "change_percent": _change(now, before),
    }


def _accounts(as_of: datetime.date) -> list[dict[str, Any]]:
    per = {
        r["financial_account_id"]: r["d"] - r["c"]
        for r in JournalLine.objects.filter(financial_account__isnull=False, entry__date__lte=as_of)
        .values("financial_account_id")
        .order_by()
        .annotate(d=Sum("debit"), c=Sum("credit"))
    }
    return [
        {
            "id": a.pk,
            "name": a.name,
            "kind": a.kind,
            "balance": money(per.get(a.pk, ZERO)),
            "_negative": per.get(a.pk, ZERO) < 0,
        }
        for a in FinancialAccount.objects.filter(is_active=True).order_by("kind", "name")
    ]


def _latest() -> list[dict[str, Any]]:
    found = [
        doc
        for model in registry.all_types().values()
        for doc in model.objects.filter(status=Status.APPROVED).order_by("-decided_at")[:LATEST]
    ]
    found.sort(key=lambda d: (d.decided_at is not None, d.decided_at, d.pk), reverse=True)
    return [
        {
            "doc_type": d.doc_type,
            "id": d.pk,
            "number": d.number,
            "doc_date": d.doc_date.isoformat(),
            "summary": d.describe(),
        }
        for d in found[:LATEST]
    ]


def _attention(as_of: datetime.date) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    waiting = sum(
        model.objects.filter(status=Status.PENDING).count()
        for model in registry.all_types().values()
    )
    out.append(
        {"key": "waiting", "count": waiting, "text": "Entries waiting approval", "to": "/approvals"}
    )
    rec = aging.receivables_aging(as_of)
    over = [r for r in rec.rows if r["_flag"]]
    old = [r for r in rec.rows if sum((r[k] for k in OLD_DAYS_BUCKETS), ZERO) > 0]
    out.append(
        {
            "key": "over_limit",
            "count": len(over),
            "text": "Customers over their credit limit",
            "names": [r["name"] for r in over],
            "to": "/reports/receivables-aging",
        }
    )
    out.append(
        {
            "key": "owing_old",
            "count": len(old),
            "text": "Customers owing for more than 60 days",
            "amount": money(sum((r["b3"] + r["b4"] for r in old), ZERO)),
            "names": [r["name"] for r in old],
            "to": "/reports/receivables-aging",
        }
    )
    pay = aging.payables_aging(as_of)
    out.append(
        {
            "key": "owed_to_vendors",
            "count": sum(1 for r in pay.rows if r["due"] > 0),
            "text": "Owed to vendors",
            "amount": money(pay.totals["due"]),  # type: ignore[index]
            "to": "/reports/payables-aging",
        }
    )
    last = carryover.previous_month(as_of.replace(day=1))
    out.append(
        {
            "key": "leftover_stock",
            "count": 0 if carryover.stock_left(last) else 1,
            "text": f"Leftover stock for {last:%Y-%m} not entered yet",
            "to": "/reports/carry-over",
            "month": f"{last:%Y-%m}",
        }
    )
    return out


def build(span: Span, as_of: datetime.date, *, period: str) -> dict[str, Any]:
    prev = same_days_last_month(span)
    now, before = _totals(span), _totals(prev)
    result_now = Decimal(month.income_expenses(span).extra["result"])
    result_before = Decimal(month.income_expenses(prev).extra["result"])
    by_day = {r["date"]: r["net"] for r in sales.daily_sales(span).rows}
    spent = _daily_expenses(span)
    cost = month.cost_summary(span)
    categories = sales.eggs_by_category(span)
    return {
        "period": {"key": period, "from": span[0].isoformat(), "to": span[1].isoformat()},
        "compared_with": {"from": prev[0].isoformat(), "to": prev[1].isoformat()},
        "as_of": as_of.isoformat(),
        "tiles": {
            "sales": _tile(now["sales"], before["sales"]),
            "collected": _tile(now["collected"], before["collected"]),
            "expenses": _tile(now["expenses"], before["expenses"]),
            "result": _tile(result_now, result_before),
        },
        "daily": [
            {
                "date": d.isoformat(),
                "sales": money(by_day.get(d, ZERO)),
                "expenses": money(spent[d]),
            }
            for d in _days(span)
        ],
        "accounts": _accounts(as_of),
        "per_box": {k: None if v is None else money(v) for k, v in cost.items() if k != "eggs"}
        | {"eggs": cost["eggs"]},
        "categories": [
            {
                "item": r["item"],
                "boxes": r["boxes"],
                "trays": r["trays"],
                "eggs": r["eggs"],
                "amount": money(r["amount"]),
            }
            for r in categories.rows
            if r["kind"] == "Eggs"
        ],
        "attention": _attention(as_of),
        "latest": _latest(),
    }
