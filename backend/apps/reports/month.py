"""Carry-over (FR-RP9), income and expenses (FR-RP6), cost per Box and margin (FR-RP10).

Information only. Carry-over adjustments are applied for calendar months that lie completely
inside the period asked for; a part-month is taken as booked.
"""

from __future__ import annotations

import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from apps.expenses.models import ExpenseHead, MoneyIn
from apps.ledger.models import Account
from apps.masters.models import Item

from . import carryover, sales
from .live import live
from .report import ZERO, Column, Report, Section

Span = tuple[datetime.date, datetime.date]
MONEY = Column("amount", "Amount", "money")


def carry_over_report(month: datetime.date, bags: Any = None) -> Report:
    co = carryover.carry_over(month)
    s = lambda label, value, strong=False: {"line": label, "amount": value, "_strong": strong}  # noqa: E731
    rows = [
        s("Net sales as booked", co.sales_booked),
        s("Plus: next month's sales made from stock left at the end of this month", co.moved_in),
        s("Less: this month's sales made from stock left last month", -co.moved_out),
        s("Adjusted sales", co.sales_adjusted, True),
        s("Feed expense as booked", co.feed_booked),
        s("Less: cost of feed left at the end of this month", -co.feed_left),
        s("Plus: cost of feed left at the end of last month", co.feed_prev),
        s("Adjusted feed expense", co.feed_adjusted, True),
        s("Other expenses", co.other_expenses),
        s("Result (adjusted sales less adjusted feed and other expenses)", co.result, True),
    ]
    egg_ids = set(Item.objects.filter(kind=Item.Kind.EGG).values_list("pk", flat=True))
    entered = []
    stock = []
    names = {i.pk: i for i in Item.objects.order_by("kind", "name")}
    try:
        suggest_for = int(bags) if bags not in (None, "") else None
    except ValueError:
        suggest_for = None
    for item in names.values():
        row = co.left.get(item.pk)
        if item.kind == Item.Kind.EGG and not item.is_active and row is None:
            continue
        qty = row.quantity if row else 0
        feed = item.kind == Item.Kind.FEED
        suggested = None
        if feed:
            suggested = carryover.suggest_unit_cost(
                month, suggest_for if suggest_for is not None else qty
            )
        stock.append(
            {
                "item_id": item.pk,
                "name": item.name,
                "kind": item.kind,
                "quantity": qty,
                "unit_cost": None if not row or row.unit_cost is None else f"{row.unit_cost:.2f}",
                "suggested_unit_cost": None if suggested is None else f"{suggested:.2f}",
            }
        )
        if row is not None:
            entered.append(
                {
                    "item": item.name,
                    "kind": "Eggs" if item.pk in egg_ids else "Feed (Bags)",
                    "left": row.quantity,
                    "unit_cost": row.unit_cost,
                    "used_next": co.used_next.get(item.pk) if item.pk in egg_ids else None,
                }
            )
    return Report(
        key="carry-over",
        title=f"Month-end carry-over: {month:%Y-%m}",
        basis=(
            "Stock left on the last day is typed by the Owner. Eggs are used up oldest first by "
            "next month's invoices and the value moves to this month; feed cost left moves to "
            "next month. Returns are not taken into account. Posts nothing."
        ),
        columns=[Column("line", "Line"), MONEY],
        rows=rows,
        as_of=carryover.month_range(month)[1],
        sections=[
            Section(
                "Stock left at the end of the month",
                [
                    Column("item", "Item"),
                    Column("kind", "Kind"),
                    Column("left", "Left (eggs / Bags)", "int"),
                    Column("unit_cost", "Cost per Bag", "money"),
                    Column("used_next", "Used by next month's invoices (eggs)", "int"),
                ],
                entered,
            )
        ],
        extra={
            "month": f"{month:%Y-%m}",
            "entered": co.entered,
            "unsold_eggs": co.unsold,
            "stock": stock,
        },
    )


def _full_month_adjustments(span: Span) -> tuple[Decimal, Decimal, int]:
    """(sales moved, feed expense change, eggs moved) over the full months of the period."""
    sales_adj, feed_adj, eggs_adj = ZERO, ZERO, 0
    for m in carryover.full_months(*span):
        co = carryover.carry_over(m)
        sales_adj += co.moved_in - co.moved_out
        feed_adj += co.feed_prev - co.feed_left
        eggs_adj += co.eggs_in - co.eggs_out
    return sales_adj, feed_adj, eggs_adj


def _net(code: str, span: Span) -> Decimal:
    return carryover._account_net({"account__code": code}, *span)


def income_expenses(span: Span) -> Report:
    start, end = span
    eggs, feed_sales = -_net("4000", span), -_net("4010", span)
    discounts, returns = _net("4200", span), _net("4100", span)
    net_sales = eggs + feed_sales - discounts - returns
    sales_adj, feed_adj, _ = _full_month_adjustments(span)
    other = -_net("4900", span)
    returned_qs = live(MoneyIn.objects, as_of=end).filter(doc_date__gte=start, head__isnull=False)
    returned_by_account: dict[int, Decimal] = {}
    for m in returned_qs.select_related("head"):
        returned_by_account[m.head.account_id] = (
            returned_by_account.get(m.head.account_id, ZERO) + m.amount
        )
    returned = sum(returned_by_account.values(), ZERO)
    income = net_sales + sales_adj + other + returned
    s = lambda label, value, strong=False: {"line": label, "amount": value, "_strong": strong}  # noqa: E731
    income_rows = [
        s("Sales: eggs", eggs),
        s("Sales: feed", feed_sales),
        s("Less: discounts given", -discounts),
        s("Less: sales returns", -returns),
        s("Net sales", net_sales, True),
        s("Carry-over: sales moved between months", sales_adj),
        s("Other income", other),
        s("Money returned on expense heads", returned),
        s("Total income", income, True),
    ]
    expense_rows: list[dict[str, Any]] = []
    total_exp = ZERO
    heads = {h.account_id: h for h in ExpenseHead.objects.all()}
    for acc in Account.objects.filter(code__startswith="5").order_by("code"):
        value = _net(acc.code, span)
        if acc.code in ("5800", "5900"):
            label = acc.name
        else:
            value += returned_by_account.get(acc.pk, ZERO)  # gross of money returned
            label = heads[acc.pk].name if acc.pk in heads else acc.name
        if value != 0:
            expense_rows.append(s(label, value))
            total_exp += value
    if feed_adj != 0:
        expense_rows.append(s("Carry-over: feed left in store", feed_adj))
        total_exp += feed_adj
    expense_rows.append(s("Total expenses", total_exp, True))
    result = income - total_exp
    return Report(
        key="income-expenses",
        title="Income and expenses",
        basis=(
            "From the journal, with returned money and other income shown apart from sales. "
            "Carry-over applies to whole calendar months inside the period. Information only."
        ),
        columns=[Column("line", "Income"), MONEY],
        rows=income_rows,
        period=span,
        sections=[
            Section("Expenses", [Column("line", "Head"), MONEY], expense_rows),
            Section(
                "Result", [Column("line", "Line"), MONEY], [s("Income less expenses", result, True)]
            ),
        ],
        extra={"result": f"{result:.2f}"},
    )


def cost_summary(span: Span) -> dict[str, Any]:
    """Expenses per Box of eggs, the average rate per Box and the margin (FR-RP10)."""
    start, end = span
    sales_adj, feed_adj, eggs_adj = _full_month_adjustments(span)
    expenses = carryover.expenses_net(start, end) + feed_adj
    sold = sum(sales._eggs_by("line__item_id", span, Item.Kind.EGG).values())
    back = sum(sales._returned_by("line__item_id", span, Item.Kind.EGG).values())
    eggs = sold - back + eggs_adj
    rate = sales.average_rate(span).totals["rate"]  # type: ignore[index]
    cost = sales.rate_per_box(expenses, eggs) if eggs > 0 else None
    margin = rate - cost if cost is not None and sold > 0 else None
    boxes = (Decimal(eggs) / sales.BOX).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {
        "expenses": expenses,
        "eggs": eggs,
        "boxes": boxes,
        "cost": cost,
        "rate": rate if sold > 0 else None,
        "margin": margin,
    }


def cost_per_box(span: Span) -> Report:
    c = cost_summary(span)
    return Report(
        key="cost-per-box",
        title="Cost per Box",
        basis=(
            "Expenses (the farm's expense accounts, carry-over included) divided by Boxes of "
            "eggs sold less returns, all categories together. Margin is the average rate per "
            "Box less the cost per Box."
        ),
        columns=[
            Column("expenses", "Expenses", "money"),
            Column("eggs", "Eggs", "int"),
            Column("boxes", "Boxes", "money"),
            Column("cost", "Cost per Box", "rate"),
            Column("rate", "Average rate per Box", "rate"),
            Column("margin", "Margin per Box", "rate"),
        ],
        rows=[c],
        period=span,
    )
