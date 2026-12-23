"""M6c: receivables and payables aging, partner balances, expense detail, monthly summary."""

from __future__ import annotations

import datetime

import pytest

from apps.approvals import services as approvals
from apps.cash.models import FinancialAccount
from apps.expenses.models import ExpenseHead
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.masters import services as masters
from apps.payments import services as payments
from apps.purchases import services as purchases
from apps.sales import services as sales
from tests.reports.helpers import D1, D2, A, egg, get, invoice, login

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
d = datetime.date


def fetch(path: str, user: str = "owner", host: str = A):  # type: ignore[no-untyped-def]
    return get(login(host, user), path, host)


def body(path: str):  # type: ignore[no-untyped-def]
    r = fetch(path)
    assert r.status_code == 200, r.content
    return r.json()


@pytest.fixture
def aging_world(farm: Farm, owner, admin):  # type: ignore[no-untyped-def]
    """Ali (credit limit 4,000): opening 1,000 (Aug 1), invoices 2,000 (Sep 15) and 3,000 (Nov 1),
    pays 1,500 on Nov 5. Bina pays 300 on Oct 1 with nothing owed. Mill: opening 700 (Sep 1) and a
    1,100 bill (Nov 5) with 400 paid the same day."""
    with farm_context(farm):
        cash = FinancialAccount.objects.get(kind="farm_cash")
        ali = masters.create_customer(actor=admin, name="Ali", credit_limit="4000.00")
        bina = masters.create_customer(actor=admin, name="Bina")
        approvals.approve(
            sales.create_opening_balance(
                actor=admin, customer_id=ali.pk, doc_date=d(2026, 8, 1), amount="1000.00"
            ),
            actor=owner,
        )
        invoice(admin, owner, ali, [egg(tray=6)], d(2026, 9, 15))  # 180 eggs at 4,000 a Box = 2,000
        invoice(admin, owner, ali, [egg(tray=9)], d(2026, 11, 1))  # 270 eggs = 3,000
        for who, amount, day in (
            (bina, "300.00", d(2026, 10, 1)),
            (ali, "1500.00", d(2026, 11, 5)),
        ):
            approvals.approve(
                payments.create_payment(
                    actor=admin,
                    customer_id=who.pk,
                    financial_account_id=cash.pk,
                    amount=amount,
                    doc_date=day,
                ),
                actor=owner,
            )
        mill = purchases.create_vendor(
            actor=admin, name="Mill", opening_balance="700.00", opening_date=d(2026, 9, 1)
        )
        for doc in purchases.VendorOpeningBalance.objects.filter(status="pending"):
            approvals.approve(doc, actor=owner)
        head = ExpenseHead.objects.order_by("pk").first()
        assert head is not None
        item = purchases.create_item(actor=admin, name="Mash", unit_label="Bag", head_id=head.pk)
        approvals.approve(
            purchases.create_bill_with_payments(
                actor=admin,
                vendor_id=mill.pk,
                doc_date=d(2026, 11, 5),
                discount="100.00",
                lines=[{"item_id": item.pk, "quantity": "10", "rate": "120.00"}],
                payments=[{"financial_account_id": cash.pk, "amount": "400.00"}],
            ),
            actor=owner,
        )
        for doc in purchases.VendorPayment.objects.filter(status="pending"):
            approvals.approve(doc, actor=owner)
    return farm


def rows_by(data, key="name"):  # type: ignore[no-untyped-def]
    return {r[key]: r for r in data["rows"]}


def test_receivables_aging_after_fifo(aging_world) -> None:  # type: ignore[no-untyped-def]
    data = body("/api/reports/receivables-aging/?as_of=2026-11-30")
    assert [r["name"] for r in data["rows"]] == ["Ali", "Bina"]
    ali, bina = data["rows"]
    # the 1,500 payment settles the opening 1,000 and 500 of September's invoice
    assert (ali["b1"], ali["b2"], ali["b3"], ali["b4"]) == ("3000.00", "0.00", "1500.00", "0.00")
    assert (ali["due"], ali["credit"], ali["limit"]) == ("4500.00", "0.00", "4000.00")
    assert ali["status"] == "Over limit" and ali["_flag"] is True
    assert (bina["due"], bina["credit"], bina["status"]) == ("0.00", "300.00", "")
    assert data["totals"]["due"] == "4500.00" and data["totals"]["credit"] == "300.00"


def test_aging_as_of_an_earlier_date_leaves_later_documents_out(aging_world) -> None:  # type: ignore[no-untyped-def]
    data = body("/api/reports/receivables-aging/?as_of=2026-11-03")
    ali = rows_by(data)["Ali"]
    # no payment yet: opening is 94 days old, September's invoice 49, November's 2
    assert (ali["b1"], ali["b2"], ali["b3"], ali["b4"]) == ("3000.00", "2000.00", "0.00", "1000.00")
    assert ali["due"] == "6000.00"
    before = body("/api/reports/receivables-aging/?as_of=2026-07-01")
    assert before["rows"] == []


def test_the_age_edges_are_30_60_and_90_days(aging_world) -> None:  # type: ignore[no-untyped-def]
    from apps.reports.aging import bucket

    assert [bucket(n) for n in (0, 30, 31, 60, 61, 90, 91, 400)] == [0, 0, 1, 1, 2, 2, 3, 3]


def test_aging_totals_match_the_ledger(aging_world) -> None:  # type: ignore[no-untyped-def]
    for day in ("2026-11-03", "2026-11-30", "2026-12-31"):
        ar = body(f"/api/reports/receivables-aging/?as_of={day}")["totals"]
        tb = {r["code"]: r for r in body(f"/api/reports/trial-balance/?as_of={day}")["rows"]}
        owed = float(ar["due"]) - float(ar["credit"])
        assert f"{owed:.2f}" == tb["1200"]["debit"], day
        ap = body(f"/api/reports/payables-aging/?as_of={day}")["totals"]
        assert ap["due"] == (tb.get("2100", {"credit": "0.00"}))["credit"], day


def test_payables_by_age(aging_world) -> None:  # type: ignore[no-untyped-def]
    data = body("/api/reports/payables-aging/?as_of=2026-11-30")
    (mill,) = data["rows"]
    # the 400 paid on the bill's day settles the older opening balance first: 300 left, 90 days old
    assert mill["name"] == "Mill"
    assert (mill["b1"], mill["b2"], mill["b3"], mill["b4"]) == ("1100.00", "0.00", "300.00", "0.00")
    assert (mill["due"], mill["credit"]) == ("1400.00", "0.00")


def test_an_advance_to_a_vendor_is_shown_not_netted(aging_world, farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        vet = purchases.create_vendor(actor=admin, name="Vet")
        cash = FinancialAccount.objects.get(kind="farm_cash")
        approvals.approve(
            purchases.create_vendor_payment(
                actor=admin,
                vendor_id=vet.pk,
                financial_account_id=cash.pk,
                amount="100.00",
                doc_date=d(2026, 11, 20),
            ),
            actor=owner,
        )
    row = rows_by(body("/api/reports/payables-aging/?as_of=2026-11-30"))["Vet"]
    assert (row["due"], row["credit"]) == ("0.00", "100.00")


def test_partner_balances_keep_the_three_balances_apart(money_world, owner) -> None:  # type: ignore[no-untyped-def]
    data = body("/api/reports/partner-balances/?as_of=2026-11-06")
    (amir,) = data["rows"]
    # he paid 200 for the farm and was repaid 100; he drew 600 against profit
    assert (amir["partner"], amir["custody"], amir["owed"], amir["profit"]) == (
        "Amir",
        "0.00",
        "100.00",
        "-600.00",
    )
    early = body("/api/reports/partner-balances/?as_of=2026-11-05")["rows"][0]
    assert (early["owed"], early["profit"]) == ("200.00", "0.00")


def test_expense_detail_lists_approved_expenses_only(money_world, owner) -> None:  # type: ignore[no-untyped-def]
    data = body("/api/reports/expense-detail/?from=2026-11-01&to=2026-11-30")
    assert [(r["paid_from"], r["amount"]) for r in data["rows"]] == [
        ("Farm Cash", "300.00"),
        ("Paid by Amir", "200.00"),
    ]  # the reversed 50 and the pending 5 are not here
    assert data["totals"]["amount"] == "500.00"
    by_head = data["sections"][0]
    assert by_head["totals"]["amount"] == "500.00" and by_head["totals"]["count"] == 2


def test_expense_detail_filters_by_head_and_period(money_world, owner, farm) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        feed = ExpenseHead.objects.get(name=money_world["head"]).pk
        other = ExpenseHead.objects.exclude(pk=feed).first()
        assert other is not None
        other_id = other.pk
    assert (
        body(f"/api/reports/expense-detail/?from=2026-11-01&to=2026-11-30&head={feed}")["totals"][
            "amount"
        ]
        == "500.00"
    )
    none = body(f"/api/reports/expense-detail/?from=2026-11-01&to=2026-11-30&head={other_id}")
    assert none["rows"] == [] and none["totals"]["amount"] == "0.00"
    assert body("/api/reports/expense-detail/?from=2026-11-06&to=2026-11-30")["rows"] == []
    for bad in ("head=abc", "head=999999"):
        assert (
            fetch(f"/api/reports/expense-detail/?from=2026-11-01&to=2026-11-30&{bad}").status_code
            == 400
        )


def test_monthly_summary_is_per_month_and_reconciles_with_the_ledger(money_world, owner) -> None:  # type: ignore[no-untyped-def]
    data = body("/api/reports/monthly-summary/?from=2026-10-01&to=2026-11-30")
    assert [r["month"] for r in data["rows"]] == ["2026-10", "2026-11"]
    oct_, nov = data["rows"]
    assert (oct_["invoices"], oct_["sales"], oct_["expenses"]) == (0, "0.00", "0.00")
    assert (nov["invoices"], nov["sales"], nov["collected"]) == (1, "4000.00", "2800.00")
    # 300 + 200 expenses, the 1,200 bill less its 100 discount, 50 cash short, and a 50 expense
    # that was reversed (nets to nothing)
    assert nov["expenses"] == "1650.00" and nov["left"] == "2350.00"
    tb = body("/api/reports/trial-balance/?as_of=2026-11-30")["rows"]
    ledger = sum(float(r["debit"]) - float(r["credit"]) for r in tb if r["code"].startswith("5"))
    assert f"{ledger:.2f}" == nov["expenses"]


def test_monthly_summary_defaults_to_twelve_months_and_caps_the_range(money_world, owner) -> None:  # type: ignore[no-untyped-def]
    assert len(body("/api/reports/monthly-summary/")["rows"]) == 12
    assert fetch("/api/reports/monthly-summary/?from=2000-01-01&to=2026-11-30").status_code == 400


def test_returns_come_off_the_months_sales(money_world, owner, farm, admin) -> None:  # type: ignore[no-untyped-def]
    from tests.reports.helpers import ret

    with farm_context(farm):
        from apps.sales.models import Invoice

        inv = Invoice.objects.get(doc_date=D1)
        ret(admin, owner, inv, [egg(tray=6)], D2)  # 180 eggs back = 2,000 at 4,000 a Box
    nov = body("/api/reports/monthly-summary/?from=2026-11-01&to=2026-11-30")["rows"][0]
    assert nov["sales"] == "2000.00"


@pytest.mark.parametrize(
    "path",
    [
        "receivables-aging/?as_of=2026-11-30",
        "payables-aging/?as_of=2026-11-30",
        "partner-balances/?as_of=2026-11-30",
        "expense-detail/?from=2026-11-01&to=2026-11-30",
        "monthly-summary/?from=2026-10-01&to=2026-11-30",
    ],
)
def test_every_new_report_downloads_as_csv_and_is_get_only(aging_world, owner, path: str) -> None:  # type: ignore[no-untyped-def]
    r = fetch(f"/api/reports/{path}&as=csv")
    assert r.status_code == 200 and r["Content-Type"].startswith("text/csv")
    assert r.content.decode().splitlines()[0]
    assert login(A, "owner").post(f"/api/reports/{path}", HTTP_HOST=A).status_code == 405
    assert fetch(f"/api/reports/{path}", "adm").status_code == 200  # Admin may read reports
