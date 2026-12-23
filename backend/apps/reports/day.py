"""Day summary (FR-RP12): one day on one page, for sharing with the partners.

Approved documents of the day (see ``live``); money by account from the journal; reversals made
on that day listed apart; entries waiting approval counted.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from decimal import Decimal
from typing import Any

from django.db.models import Sum

from apps.approvals import registry
from apps.approvals.models import Status
from apps.cash.models import CashAdjustment, CashOpeningBalance, FinancialAccount, Transfer
from apps.expenses.models import Expense, MoneyIn, Reimbursement
from apps.ledger import selectors
from apps.ledger.models import JournalEntry, JournalLine
from apps.partners.models import Partner, Withdrawal
from apps.payments.models import CustomerRefund, Payment
from apps.purchases.models import PurchaseBill, VendorPayment
from apps.returns.models import SalesReturn
from apps.sales.models import Invoice

from .live import live
from .report import ZERO, Column, Report, Section


def _sum(qs: Any) -> Decimal:
    return qs.aggregate(t=Sum("amount"))["t"] or ZERO


def _money_by_account(day: datetime.date) -> Section:
    rows: list[dict[str, Any]] = []
    tot: dict[str, Decimal] = defaultdict(lambda: ZERO)
    lines = JournalLine.objects.filter(financial_account__isnull=False)
    before = {
        r["financial_account_id"]: r["d"] - r["c"]
        for r in lines.filter(entry__date__lt=day)
        .values("financial_account_id")
        .order_by()
        .annotate(d=Sum("debit"), c=Sum("credit"))
    }
    today = {
        r["financial_account_id"]: (r["d"], r["c"])
        for r in lines.filter(entry__date=day)
        .values("financial_account_id")
        .order_by()
        .annotate(d=Sum("debit"), c=Sum("credit"))
    }
    for a in FinancialAccount.objects.order_by("kind", "name"):
        opening = before.get(a.pk, ZERO)
        got, paid = today.get(a.pk, (ZERO, ZERO))
        rows.append(
            {
                "account": a.name,
                "opening": opening,
                "received": got,
                "paid": paid,
                "closing": opening + got - paid,
            }
        )
        for k, v in (("opening", opening), ("received", got), ("paid", paid)):
            tot[k] += v
    tot["closing"] = tot["opening"] + tot["received"] - tot["paid"]
    return Section(
        "Money by account",
        [
            Column("account", "Account"),
            Column("opening", "Opening", "money"),
            Column("received", "Received", "money"),
            Column("paid", "Paid out", "money"),
            Column("closing", "Closing", "money"),
        ],
        rows,
        {"account": "Total", **tot},
    )


def _balances(day: datetime.date) -> tuple[Section, Section]:
    code = {"1300": "custody", "2200": "owed", "3100": "profit"}
    per: dict[int, dict[str, Decimal]] = defaultdict(
        lambda: {"custody": ZERO, "owed": ZERO, "profit": ZERO}
    )
    q = (
        JournalLine.objects.filter(
            partner__isnull=False, entry__date__lte=day, account__code__in=list(code)
        )
        .values("partner_id", "account__code")
        .order_by()
        .annotate(d=Sum("debit"), c=Sum("credit"))
    )
    for r in q:
        kind = code[r["account__code"]]
        per[r["partner_id"]][kind] = (r["d"] - r["c"]) if kind == "custody" else (r["c"] - r["d"])
    names = {p.pk: p.name for p in Partner.objects.all()}
    rows = [{"partner": names.get(pid, f"#{pid}"), **v} for pid, v in sorted(per.items())]
    partners = Section(
        "Partner balances (end of day)",
        [
            Column("partner", "Partner"),
            Column("custody", "Money held for farm", "money"),
            Column("owed", "Farm owes partner", "money"),
            Column("profit", "Profit / drawings", "money"),
        ],
        rows,
    )
    tb = dict(selectors.trial_balance(day))
    owed = Section(
        "Owed (end of day)",
        [Column("line", "Balance"), Column("amount", "Amount", "money")],
        [
            {"line": "Customers owe us", "amount": tb.get("1200", ZERO)},
            {"line": "We owe vendors", "amount": -tb.get("2100", ZERO)},
        ],
    )
    return partners, owed


def day_summary(day: datetime.date) -> Report:
    inv = live(Invoice.objects, day=day).select_related("customer").order_by("number")
    rets = live(SalesReturn.objects, day=day).select_related("customer").order_by("number")
    pays = (
        live(Payment.objects, day=day)
        .select_related("customer", "financial_account")
        .order_by("number")
    )
    exps = live(Expense.objects, day=day).select_related(
        "head", "financial_account", "paid_by_partner"
    )
    bills = live(PurchaseBill.objects, day=day).select_related("vendor").order_by("number")
    vpays = (
        live(VendorPayment.objects, day=day)
        .select_related("vendor", "financial_account")
        .order_by("number")
    )
    wdr, rmb = live(Withdrawal.objects, day=day), live(Reimbursement.objects, day=day)
    rfd, minn = live(CustomerRefund.objects, day=day), live(MoneyIn.objects, day=day)

    sales_net = sum((i.net_total for i in inv), ZERO)
    summary = [
        ("Sales after discounts", sales_net),
        ("Returns", -_sum(rets)),
        ("Collected from customers", _sum(pays)),
        ("Other money in", _sum(minn)),
        ("Expenses", _sum(exps)),
        ("Vendor bills", sum((b.net_total for b in bills), ZERO)),
        ("Paid to vendors", _sum(vpays)),
        ("Paid to partners", _sum(wdr) + _sum(rmb)),
        ("Refunded to customers", _sum(rfd)),
    ]

    sales = [
        {"number": i.number, "kind": "Invoice", "who": i.customer.name, "amount": i.net_total}
        for i in inv
    ]
    sales += [
        {"number": r.number, "kind": "Return", "who": r.customer.name, "amount": -r.amount}
        for r in rets
    ]
    collected = [
        {
            "number": p.number,
            "who": p.customer.name,
            "account": p.financial_account.name,
            "amount": p.amount,
        }
        for p in pays
    ]
    spent: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    for e in exps:
        paid_from = (
            f"Paid by {e.paid_by_partner.name}"
            if e.paid_by_partner
            else (e.financial_account.name if e.financial_account else "")
        )
        spent[(e.head.name, paid_from)] += e.amount
    expenses = [{"head": h, "paid_from": f, "amount": a} for (h, f), a in sorted(spent.items())]
    vendors = [
        {
            "number": b.number,
            "kind": "Bill",
            "vendor": b.vendor.name,
            "account": "",
            "amount": b.net_total,
        }
        for b in bills
    ]
    vendors += [
        {
            "number": v.number,
            "kind": "Payment",
            "vendor": v.vendor.name,
            "account": v.financial_account.name,
            "amount": v.amount,
        }
        for v in vpays
    ]

    other: list[dict[str, Any]] = []
    for label, qs in (
        ("Opening balance", live(CashOpeningBalance.objects, day=day)),
        ("Transfer", live(Transfer.objects, day=day)),
        ("Cash adjustment", live(CashAdjustment.objects, day=day)),
        ("Money in", minn),
        ("Partner withdrawal", wdr),
        ("Partner reimbursement", rmb),
        ("Customer refund", rfd),
    ):
        other += [
            {"kind": label, "number": d.number, "detail": d.describe(), "amount": d.amount}
            for d in qs.order_by("number")
        ]

    reversals = [
        {"entry": e.number, "what": e.memo, "reason": e.reason}
        for e in JournalEntry.objects.filter(date=day, reverses__isnull=False).order_by("number")
    ]
    waiting_all = waiting_day = 0
    for model in registry.all_types().values():
        pending = model.objects.filter(status=Status.PENDING)
        waiting_all += pending.count()
        waiting_day += pending.filter(doc_date=day).count()

    partners, owed = _balances(day)
    money = Column("amount", "Amount", "money")
    sections = [
        _money_by_account(day),
        Section(
            "Sales",
            [Column("number", "Number"), Column("kind", "Kind"), Column("who", "Customer"), money],
            sales,
        ),
        Section(
            "Payments collected",
            [
                Column("number", "Number"),
                Column("who", "Customer"),
                Column("account", "Received into"),
                money,
            ],
            collected,
        ),
        Section(
            "Expenses by head",
            [Column("head", "Head"), Column("paid_from", "Paid from"), money],
            expenses,
        ),
        Section(
            "Vendor bills and payments",
            [
                Column("number", "Number"),
                Column("kind", "Kind"),
                Column("vendor", "Vendor"),
                Column("account", "Paid from"),
                money,
            ],
            vendors,
        ),
        Section(
            "Other money movements",
            [Column("kind", "Kind"), Column("number", "Number"), Column("detail", "Detail"), money],
            other,
        ),
        Section(
            "Reversals dated this day",
            [Column("entry", "Entry"), Column("what", "What"), Column("reason", "Reason")],
            reversals,
        ),
        partners,
        owed,
        Section(
            "Entries waiting approval",
            [Column("line", "Entries"), Column("count", "Count", "int")],
            [
                {"line": "Dated this day", "count": waiting_day},
                {"line": "All dates", "count": waiting_all},
            ],
        ),
    ]
    return Report(
        key="day-summary",
        title="Day summary",
        basis="Approved entries only. Money by account comes from the journal, reversals included.",
        columns=[Column("line", "Today"), money],
        rows=[{"line": label, "amount": value} for label, value in summary],
        as_of=day,
        sections=sections,
    )
