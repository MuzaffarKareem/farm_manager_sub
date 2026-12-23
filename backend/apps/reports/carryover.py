"""Month-end carry-over (FR-RP9): information only, posts nothing.

The Owner types the stock left on the last day of a month. Eggs: next month's approved invoice
lines of that item use them up, oldest first (invoice date, then number, then line order); the
value of that part counts toward the earlier month. Feed: the cost of the Bags left comes off
that month's feed expense and is added to the next month's.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.db import transaction
from django.db.models import Sum

from apps.approvals.models import Status
from apps.approvals.services import require_owner
from apps.audit import services as audit
from apps.expenses.models import ExpenseHead
from apps.ledger.models import JournalLine
from apps.masters.models import Item
from apps.purchases.models import PurchaseBillLine
from apps.returns.models import SalesReturn
from apps.sales.models import Invoice, InvoiceLine

from .models import LeftoverStock
from .report import ZERO, ReportError

CENT = Decimal("0.01")
FEED_HEAD = "Feed"


def month_range(month: datetime.date) -> tuple[datetime.date, datetime.date]:
    nxt = (month.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    return month, nxt - datetime.timedelta(days=1)


def previous_month(month: datetime.date) -> datetime.date:
    return (month - datetime.timedelta(days=1)).replace(day=1)


def next_month(month: datetime.date) -> datetime.date:
    return month_range(month)[1] + datetime.timedelta(days=1)


def parse_month(text: Any) -> datetime.date:
    try:
        year, mon = str(text).split("-")
        return datetime.date(int(year), int(mon), 1)
    except (ValueError, TypeError) as exc:
        raise ReportError("Month must be YYYY-MM") from exc


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def stock_left(month: datetime.date) -> dict[int, LeftoverStock]:
    return {r.item_id: r for r in LeftoverStock.objects.filter(month=month)}


def feed_cost(rows: dict[int, LeftoverStock]) -> Decimal:
    """Cost of the feed Bags left: Bags x cost per Bag, rounded half-up once."""
    feed_items = set(Item.objects.filter(kind=Item.Kind.FEED).values_list("pk", flat=True))
    total = sum(
        (
            Decimal(r.quantity) * (r.unit_cost or ZERO)
            for r in rows.values()
            if r.item_id in feed_items
        ),
        ZERO,
    )
    return _cents(total)


def used_up(month: datetime.date, left: dict[int, int]) -> tuple[Decimal, dict[int, int]]:
    """The old stock ``left`` (eggs per item) used by invoices of ``month``: value (at each line's
    own rate, less the invoice's discount share) and eggs used per item."""
    remaining = {k: v for k, v in left.items() if v > 0}
    value, used = ZERO, {k: 0 for k in remaining}
    if not remaining:
        return value, used
    start, end = month_range(month)
    lines = (
        InvoiceLine.objects.filter(
            invoice__status=Status.APPROVED,
            invoice__doc_date__range=(start, end),
            item_id__in=list(remaining),
        )
        .select_related("invoice")
        .prefetch_related("parts__unit")
        .order_by("invoice__doc_date", "invoice__number", "position")
    )
    for line in lines:
        want = remaining[line.item_id]
        if want <= 0:
            continue
        eggs = sum(p.quantity * (p.unit.eggs or 1) for p in line.parts.all())
        take = min(want, eggs)
        if take <= 0:
            continue
        inv = line.invoice
        share = inv.net_total / inv.lines_total if inv.lines_total else Decimal(1)
        value += line.amount * Decimal(take) / Decimal(eggs) * share
        remaining[line.item_id] -= take
        used[line.item_id] += take
    return _cents(value), used


def _account_net(codes: Any, start: datetime.date, end: datetime.date) -> Decimal:
    t = JournalLine.objects.filter(entry__date__range=(start, end), **codes).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (t["d"] or ZERO) - (t["c"] or ZERO)


def expenses_net(start: datetime.date, end: datetime.date) -> Decimal:
    """The farm's expense accounts (code 5...), debit less credit, from the journal."""
    return _account_net({"account__code__startswith": "5"}, start, end)


def net_sales(start: datetime.date, end: datetime.date) -> Decimal:
    inv = Invoice.objects.filter(status=Status.APPROVED, doc_date__range=(start, end))
    ret = SalesReturn.objects.filter(status=Status.APPROVED, doc_date__range=(start, end))
    return (inv.aggregate(t=Sum("net_total"))["t"] or ZERO) - (
        ret.aggregate(t=Sum("amount"))["t"] or ZERO
    )


@dataclass
class CarryOver:
    month: datetime.date
    sales_booked: Decimal = ZERO
    moved_in: Decimal = ZERO  # next month's sales that used this month's leftover
    moved_out: Decimal = ZERO  # this month's sales that used last month's leftover
    eggs_in: int = 0
    eggs_out: int = 0
    unsold: int = 0  # eggs left at the end of the month that next month has not used (yet)
    feed_booked: Decimal = ZERO
    feed_left: Decimal = ZERO
    feed_prev: Decimal = ZERO
    other_expenses: Decimal = ZERO
    entered: bool = False
    left: dict[int, LeftoverStock] = field(default_factory=dict)
    used_next: dict[int, int] = field(default_factory=dict)

    @property
    def sales_adjusted(self) -> Decimal:
        return self.sales_booked + self.moved_in - self.moved_out

    @property
    def feed_adjusted(self) -> Decimal:
        return self.feed_booked - self.feed_left + self.feed_prev

    @property
    def result(self) -> Decimal:
        return self.sales_adjusted - self.feed_adjusted - self.other_expenses


def carry_over(month: datetime.date) -> CarryOver:
    start, end = month_range(month)
    left_now = stock_left(month)
    left_prev = stock_left(previous_month(month))
    co = CarryOver(month, left=left_now, entered=bool(left_now))
    co.sales_booked = net_sales(start, end)
    egg_ids = set(Item.objects.filter(kind=Item.Kind.EGG).values_list("pk", flat=True))
    now_eggs = {k: r.quantity for k, r in left_now.items() if k in egg_ids}
    prev_eggs = {k: r.quantity for k, r in left_prev.items() if k in egg_ids}
    co.moved_in, co.used_next = used_up(next_month(month), now_eggs)
    co.moved_out, used_here = used_up(month, prev_eggs)
    co.eggs_in, co.eggs_out = sum(co.used_next.values()), sum(used_here.values())
    co.unsold = sum(now_eggs.values()) - co.eggs_in
    head = ExpenseHead.objects.filter(name=FEED_HEAD).select_related("account").first()
    feed_booked = ZERO
    if head is not None:
        feed_booked = _account_net({"account_id": head.account_id}, start, end)
    co.feed_booked = feed_booked
    co.other_expenses = expenses_net(start, end) - feed_booked
    co.feed_left, co.feed_prev = feed_cost(left_now), feed_cost(left_prev)
    return co


def full_months(start: datetime.date, end: datetime.date) -> list[datetime.date]:
    """Calendar months that lie completely inside [start, end]."""
    out = []
    cur = start if start.day == 1 else next_month(start)
    while month_range(cur)[1] <= end:
        out.append(cur)
        cur = next_month(cur)
    return out


def suggest_unit_cost(month: datetime.date, bags: int) -> Decimal | None:
    """Cost of one Bag taken from the latest feed bills (newest first) until ``bags`` are
    covered; the oldest bill used is used only for the part still needed."""
    if bags <= 0:
        return None
    lines = (
        PurchaseBillLine.objects.filter(
            bill__status=Status.APPROVED,
            bill__doc_date__lte=month_range(month)[1],
            item__head__name=FEED_HEAD,
        )
        .select_related("bill")
        .order_by("-bill__doc_date", "-bill__id", "-position")
    )
    need, cost = Decimal(bags), ZERO
    for line in lines:
        take = min(need, line.quantity)
        cost += take * line.rate
        need -= take
        if need <= 0:
            break
    covered = Decimal(bags) - need
    return _cents(cost / covered) if covered > 0 else None


def set_stock(
    *, actor: Any, month: datetime.date, eggs: Any, feed: Any, today: datetime.date
) -> None:
    """Owner only. Replace what was left at the end of ``month``; audited."""
    require_owner(actor)
    if month > today.replace(day=1):
        raise ReportError("Stock cannot be entered for a month that has not started")
    if not isinstance(eggs, dict) or (feed is not None and not isinstance(feed, dict)):
        raise ReportError("Send eggs as {item id: eggs} and feed as {bags, cost_per_bag}")
    wanted: dict[int, tuple[int, Decimal | None]] = {}
    egg_ids = set(Item.objects.filter(kind=Item.Kind.EGG).values_list("pk", flat=True))
    for key, value in eggs.items():
        try:
            item_id, qty = int(key), int(str(value))
        except ValueError as exc:
            raise ReportError("Eggs must be whole numbers") from exc
        if item_id not in egg_ids:
            raise ReportError("Unknown egg item")
        if qty < 0:
            raise ReportError("Quantities cannot be negative")
        wanted[item_id] = (qty, None)
    if feed:
        feed_item = Item.objects.filter(kind=Item.Kind.FEED).order_by("pk").first()
        if feed_item is None:
            raise ReportError("This farm has no feed item")
        try:
            bags = int(str(feed.get("bags", 0)))
            cost = Decimal(str(feed.get("cost_per_bag", "0")))
        except (ValueError, ArithmeticError) as exc:
            raise ReportError("Feed needs whole Bags and a cost per Bag") from exc
        if bags < 0 or cost < 0 or cost != _cents(cost):
            raise ReportError("Feed Bags and cost cannot be negative; cost has two decimals")
        wanted[feed_item.pk] = (bags, cost)
    with transaction.atomic():
        for item_id, (qty, unit) in wanted.items():
            row = LeftoverStock.objects.filter(month=month, item_id=item_id).first()
            before = (
                None if row is None else {"quantity": row.quantity, "unit_cost": str(row.unit_cost)}
            )
            if row is None:
                row = LeftoverStock(month=month, item_id=item_id)
            row.quantity, row.unit_cost, row.entered_by = qty, unit, actor
            row.save()
            audit.record(
                actor,
                "leftover_stock.set",
                "leftover_stock",
                row.pk,
                before=before,
                after={
                    "month": month.isoformat(),
                    "item": item_id,
                    "quantity": qty,
                    "unit_cost": None if unit is None else str(unit),
                },
            )
