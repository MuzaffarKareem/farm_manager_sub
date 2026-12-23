"""M6 acceptance: "Reports reconcile with the ledger; trial balance balances" (PLAN 9.6 item 1).

The M5 random mix of documents (invoices, returns, refunds, payments, bills, vendor payments,
credit notes, opening balances, reversals) runs on TWO farms. After every step each farm's reports
are compared with the ledger and with the documents; the dashboard is compared with the reports.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from decimal import Decimal
from typing import Any

import pytest
from django.db.models import Sum
from hypothesis import HealthCheck, given, settings

from apps.approvals.models import Status
from apps.cash.models import FinancialAccount
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.ledger import selectors
from apps.ledger.models import JournalLine
from apps.masters.models import Customer
from apps.purchases.models import Vendor
from apps.reports import aging, dashboard, money, sales
from apps.reports.report import Report
from apps.returns.models import SalesReturn
from apps.sales.models import Invoice
from tests.purchases.test_m5_properties import ops_st, step, world5

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
ZERO = Decimal("0.00")
SPAN = (datetime.date(2026, 11, 1), datetime.date(2026, 11, 30))
AS_OF = SPAN[1]


def d(text: Any) -> Decimal:
    return Decimal(str(text))


def reconcile(farm: Farm, w: dict[str, Any]) -> None:
    with farm_context(farm):
        # 1. The trial balance balances and equals the journal.
        tb = money.trial_balance(AS_OF)
        assert tb.extra["balanced"] is True
        lines = JournalLine.objects.aggregate(d=Sum("debit"), c=Sum("credit"))
        assert (lines["d"] or ZERO) == (lines["c"] or ZERO)
        assert tb.totals["debit"] == tb.totals["credit"]  # type: ignore[index]

        # 2. The money check agrees: documents say what the accounts hold.
        check = money.money_check(AS_OF)
        assert check.extra["ok"] is True and check.extra["difference"] == "0.00"

        # 3. Sales equal the approved invoices less approved returns.
        net = sum((i.net_total for i in Invoice.objects.filter(status=Status.APPROVED)), ZERO)
        back = sum((r.amount for r in SalesReturn.objects.filter(status=Status.APPROVED)), ZERO)
        daily = sales.daily_sales(SPAN)
        assert daily.totals["net"] == net - back  # type: ignore[index]
        assert sum((r["net"] for r in daily.rows), ZERO) == net - back

        # 4. Aging totals equal what customers owe and what the farm owes vendors.
        rec = aging.receivables_aging(AS_OF).totals
        owed = sum((selectors.customer_balance(c.pk) for c in Customer.objects.all()), ZERO)
        assert rec["due"] - rec["credit"] == owed  # type: ignore[index]
        pay = aging.payables_aging(AS_OF).totals
        from apps.purchases import selectors as payables

        due = sum((payables.vendor_balance(v.pk) for v in Vendor.objects.all()), ZERO)
        assert pay["due"] - pay["credit"] == due  # type: ignore[index]

        # 5. Every cash book closes on its account's ledger balance.
        for account in FinancialAccount.objects.all():
            book = money.cash_book(account.pk, SPAN)
            assert book.totals["balance"] == selectors.financial_account_balance(account.pk)  # type: ignore[index]

        # 6. The dashboard equals the reports behind it.
        dash = dashboard.build(SPAN, AS_OF, period="custom")
        assert d(dash["tiles"]["sales"]["value"]) == net - back
        assert sum((d(x["sales"]) for x in dash["daily"]), ZERO) == net - back
        assert sum((d(x["balance"]) for x in dash["accounts"]), ZERO) == sum(
            (
                selectors.financial_account_balance(a.pk)
                for a in FinancialAccount.objects.filter(is_active=True)
            ),
            ZERO,
        )
        spent = _expenses()
        assert d(dash["tiles"]["expenses"]["value"]) == spent
        assert sum((d(x["expenses"]) for x in dash["daily"]), ZERO) == spent
        assert d(dash["tiles"]["result"]["value"]) == _result()
        assert d(dash["tiles"]["collected"]["value"]) == d(
            _report_total(sales.payments_received(SPAN, "customer"), "received")
        )
        for acc in dash["accounts"]:
            assert d(acc["balance"]) == selectors.financial_account_balance(acc["id"])


def _report_total(report: Report, key: str) -> Any:
    assert report.totals is not None
    return report.totals[key]


def _expenses() -> Decimal:
    t = JournalLine.objects.filter(account__code__startswith="5").aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (t["d"] or ZERO) - (t["c"] or ZERO)


def _result() -> Decimal:
    inc = JournalLine.objects.filter(account__code__startswith="4").aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return ((inc["c"] or ZERO) - (inc["d"] or ZERO)) - _expenses()


@settings(
    max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(ops=ops_st)
def test_every_report_reconciles_with_the_ledger_on_both_farms(
    farm_a: Farm, farm_b: Farm, ops: list[tuple[int, str, int, int, int]]
) -> None:
    worlds = {0: world5(farm_a), 1: world5(farm_b)}
    farms = {0: farm_a, 1: farm_b}
    docs: dict[int, list[Any]] = defaultdict(list)
    for which, kind, a, b, c in ops:
        with farm_context(farms[which]):
            step(worlds[which], docs[which], kind, a, b, c)
        reconcile(farms[which], worlds[which])
    for which in (0, 1):
        reconcile(farms[which], worlds[which])
