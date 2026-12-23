"""M6d: month-end carry-over, income and expenses, cost per Box (FR-RP9, RP6, RP10)."""

from __future__ import annotations

import datetime
import json

import pytest

from apps.approvals import services as approvals
from apps.audit.models import AuditEvent
from apps.cash import services as cash_services
from apps.cash.models import FinancialAccount
from apps.expenses import services as expenses
from apps.expenses.models import ExpenseHead
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.masters import services as masters
from apps.masters.models import Item
from apps.purchases import services as purchases
from apps.reports.models import LeftoverStock
from tests.conftest import make_member
from tests.reports.helpers import A, B, egg, get, invoice, login

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
d = datetime.date
URL = "/api/reports/carry-over/"


def fetch(path: str, user: str = "owner", host: str = A):  # type: ignore[no-untyped-def]
    return get(login(host, user), path, host)


def body(path: str):  # type: ignore[no-untyped-def]
    r = fetch(path)
    assert r.status_code == 200, r.content
    return r.json()


def put(user: str, data: dict, host: str = A):  # type: ignore[no-untyped-def,type-arg]
    return login(host, user).put(
        URL, json.dumps(data), content_type="application/json", HTTP_HOST=host
    )


def lines(data):  # type: ignore[no-untyped-def]
    return {r["line"]: r["amount"] for r in data["rows"]}


@pytest.fixture
def carry_world(farm: Farm, owner, admin):  # type: ignore[no-untyped-def]
    """October and November. Sales: Oct 10 Boxes at 4,000; Nov 5 Boxes at 4,200 (1,000 discount,
    so 20,000 net) and 3 Boxes at 4,400. Feed bills: 50 Bags at 100 and 50 at 120 in October, 40
    at 130 in November. Transport 700 in October and 100 of it returned in November."""
    with farm_context(farm):
        cash = FinancialAccount.objects.get(kind="farm_cash")
        approvals.approve(
            cash_services.create_opening_balance(
                actor=owner,
                financial_account_id=cash.pk,
                amount="10000.00",
                doc_date=d(2026, 10, 1),
            ),
            actor=owner,
        )
        ali = masters.create_customer(actor=admin, name="Ali")
        invoice(admin, owner, ali, [egg(box=10)], d(2026, 10, 20))
        invoice(admin, owner, ali, [egg(rate="4200.00", box=5)], d(2026, 11, 2), discount="1000.00")
        invoice(admin, owner, ali, [egg(rate="4400.00", box=3)], d(2026, 11, 10))
        feed = ExpenseHead.objects.get(name="Feed")
        transport = ExpenseHead.objects.get(name="Transport")
        mill = purchases.create_vendor(actor=admin, name="Mill")
        mash = purchases.create_item(actor=admin, name="Mash", unit_label="Bag", head_id=feed.pk)
        for day, qty, rate in (
            (d(2026, 10, 10), "50", "100.00"),
            (d(2026, 10, 25), "50", "120.00"),
            (d(2026, 11, 15), "40", "130.00"),
        ):
            approvals.approve(
                purchases.create_bill(
                    actor=admin,
                    vendor_id=mill.pk,
                    doc_date=day,
                    lines=[{"item_id": mash.pk, "quantity": qty, "rate": rate}],
                ),
                actor=owner,
            )
        approvals.approve(
            expenses.create_expense(
                actor=admin,
                head_id=transport.pk,
                amount="700.00",
                doc_date=d(2026, 10, 15),
                financial_account_id=cash.pk,
            ),
            actor=owner,
        )
        approvals.approve(
            expenses.create_money_in(
                actor=admin,
                financial_account_id=cash.pk,
                amount="100.00",
                doc_date=d(2026, 11, 20),
                memo="Part of the transport refunded",
                head_id=transport.pk,
            ),
            actor=owner,
        )
        l1 = Item.objects.get(name="L1").pk
    return {"l1": l1}


def enter_both(world):  # type: ignore[no-untyped-def]
    l1 = str(world["l1"])
    assert (
        put(
            "owner",
            {
                "month": "2026-10",
                "eggs": {l1: 2000},
                "feed": {"bags": 60, "cost_per_bag": "116.67"},
            },
        ).status_code
        == 200
    )
    assert (
        put(
            "owner",
            {"month": "2026-11", "eggs": {l1: 500}, "feed": {"bags": 20, "cost_per_bag": "130.00"}},
        ).status_code
        == 200
    )


def test_nothing_entered_means_no_adjustment(carry_world) -> None:  # type: ignore[no-untyped-def]
    data = body(f"{URL}?month=2026-10")
    assert data["entered"] is False
    got = lines(data)
    assert got["Net sales as booked"] == "40000.00" and got["Adjusted sales"] == "40000.00"
    assert got["Adjusted feed expense"] == "11000.00" and got["Other expenses"] == "700.00"


def test_carry_over_moves_sales_and_feed_between_months(carry_world) -> None:  # type: ignore[no-untyped-def]
    enter_both(carry_world)
    oct_ = body(f"{URL}?month=2026-10")
    g = lines(oct_)
    # 2,000 eggs left: all 1,800 of the first November line (net 20,000 after its discount share)
    # and 200 of 1,080 eggs on the next (13,200 x 200/1,080 = 2,444.44)
    assert g["Plus: next month's sales made from stock left at the end of this month"] == "22444.44"
    assert g["Adjusted sales"] == "62444.44"
    assert g["Less: cost of feed left at the end of this month"] == "-7000.20"  # 60 x 116.67
    assert g["Adjusted feed expense"] == "3999.80"
    assert g["Result (adjusted sales less adjusted feed and other expenses)"] == "57744.64"
    assert oct_["unsold_eggs"] == 0
    nov = lines(body(f"{URL}?month=2026-11"))
    assert nov["Net sales as booked"] == "33200.00"
    assert nov["Less: this month's sales made from stock left last month"] == "-22444.44"
    assert nov["Adjusted sales"] == "10755.56"
    assert nov["Plus: cost of feed left at the end of last month"] == "7000.20"
    assert nov["Adjusted feed expense"] == "9600.20"  # 5,200 - 2,600 + 7,000.20
    assert nov["Other expenses"] == "-100.00"  # the returned transport money
    assert nov["Result (adjusted sales less adjusted feed and other expenses)"] == "1255.36"
    assert body(f"{URL}?month=2026-11")["unsold_eggs"] == 500  # nothing sold in December yet


def test_two_months_net_to_the_booked_totals(carry_world) -> None:  # type: ignore[no-untyped-def]
    """Moving value between months never creates or loses any: with nothing left at the end of
    the last month the two months' adjusted figures equal the booked ones."""
    l1 = str(carry_world["l1"])
    assert put("owner", {"month": "2026-10", "eggs": {l1: 2000}}).status_code == 200
    a, b = lines(body(f"{URL}?month=2026-10")), lines(body(f"{URL}?month=2026-11"))
    assert float(a["Adjusted sales"]) + float(b["Adjusted sales"]) == pytest.approx(73200.0)


def test_old_stock_is_capped_by_what_next_month_sold(carry_world) -> None:  # type: ignore[no-untyped-def]
    l1 = str(carry_world["l1"])
    put("owner", {"month": "2026-10", "eggs": {l1: 5000}})  # more than November sold (2,880)
    data = body(f"{URL}?month=2026-10")
    assert data["unsold_eggs"] == 2120
    assert (
        lines(data)["Plus: next month's sales made from stock left at the end of this month"]
        == "33200.00"
    )


def test_feed_cost_suggestion_comes_from_the_newest_bills(carry_world) -> None:  # type: ignore[no-untyped-def]
    got = {n: body(f"{URL}?month=2026-10&bags={n}")["stock"] for n in (50, 60, 100, 120)}
    cost = {
        n: [s for s in rows if s["kind"] == "feed"][0]["suggested_unit_cost"]
        for n, rows in got.items()
    }
    # newest first: 50 at 120 (October 25), then 50 at 100 (October 10); November's bill is later
    assert cost == {50: "120.00", 60: "116.67", 100: "110.00", 120: "110.00"}


def test_only_the_owner_can_enter_stock_and_it_is_audited(carry_world, farm) -> None:  # type: ignore[no-untyped-def]
    l1 = str(carry_world["l1"])
    assert put("adm", {"month": "2026-10", "eggs": {l1: 10}}).status_code == 403
    assert put("owner", {"month": "2026-10", "eggs": {l1: 10}}).status_code == 200
    assert put("owner", {"month": "2026-10", "eggs": {l1: 25}}).status_code == 200  # replaces
    with farm_context(farm):
        rows = LeftoverStock.objects.filter(month=d(2026, 10, 1))
        assert [r.quantity for r in rows] == [25]
        events = list(AuditEvent.objects.filter(action="leftover_stock.set").order_by("pk"))
        assert (
            len(events) == 2
            and events[1].before["quantity"] == 10
            and events[1].after["quantity"] == 25
        )
    stock = body(f"{URL}?month=2026-10")["stock"]
    assert [x["quantity"] for x in stock if x["item_id"] == int(l1)] == [25]
    assert fetch(f"{URL}?month=2026-10", "adm").status_code == 200  # Admin may read it


@pytest.mark.parametrize(
    "payload",
    [
        {"month": "2026-10", "eggs": {"1": -5}},
        {"month": "2026-10", "eggs": {"999999": 5}},
        {"month": "2026-10", "eggs": {"abc": 5}},
        {"month": "2026-10", "eggs": {"1": "x"}},
        {"month": "October", "eggs": {}},
        {"month": "2099-01", "eggs": {}},
        {"month": "2026-10", "eggs": {}, "feed": {"bags": 5, "cost_per_bag": "-1"}},
        {"month": "2026-10", "eggs": {}, "feed": {"bags": 5, "cost_per_bag": "1.234"}},
        {"month": "2026-10", "eggs": {}, "feed": {"bags": -5, "cost_per_bag": "1"}},
        {"month": "2026-10", "eggs": [1, 2]},
    ],
)
def test_bad_stock_entries_are_refused(carry_world, payload) -> None:  # type: ignore[no-untyped-def]
    r = put("owner", payload)
    assert r.status_code == 400, (payload, r.content)


def test_a_feed_item_cannot_be_entered_as_eggs(carry_world, farm) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bags = Item.objects.get(name="Feed Bags").pk
    assert put("owner", {"month": "2026-10", "eggs": {str(bags): 3}}).status_code == 400


def test_income_and_expenses_without_carry_over_equal_the_ledger(carry_world) -> None:  # type: ignore[no-untyped-def]
    data = body("/api/reports/income-expenses/?from=2026-10-01&to=2026-11-30")
    inc = lines(data)
    assert inc["Net sales"] == "73200.00" and inc["Money returned on expense heads"] == "100.00"
    assert (
        inc["Total income"] == "73300.00"
        and inc["Carry-over: sales moved between months"] == "0.00"
    )
    exp = {r["line"]: r["amount"] for r in data["sections"][0]["rows"]}
    assert exp["Feed"] == "16200.00" and exp["Transport"] == "700.00"  # transport shown gross
    assert exp["Total expenses"] == "16900.00"
    assert data["result"] == "56400.00"
    tb = {r["code"]: r for r in body("/api/reports/trial-balance/?as_of=2026-11-30")["rows"]}
    income = sum(float(r["credit"]) - float(r["debit"]) for c, r in tb.items() if c.startswith("4"))
    spent = sum(float(r["debit"]) - float(r["credit"]) for c, r in tb.items() if c.startswith("5"))
    assert f"{income - spent:.2f}" == data["sections"][1]["rows"][0]["amount"] == "56400.00"


def test_income_and_expenses_include_carry_over_for_whole_months(carry_world) -> None:  # type: ignore[no-untyped-def]
    enter_both(carry_world)
    both = body("/api/reports/income-expenses/?from=2026-10-01&to=2026-11-30")
    assert (
        lines(both)["Carry-over: sales moved between months"] == "0.00"
    )  # +22,444.44 and -22,444.44
    exp = {r["line"]: r["amount"] for r in both["sections"][0]["rows"]}
    assert exp["Carry-over: feed left in store"] == "-2600.00"
    assert exp["Total expenses"] == "14300.00"
    assert both["sections"][1]["rows"][0]["amount"] == "59000.00"
    october = body("/api/reports/income-expenses/?from=2026-10-01&to=2026-10-31")
    assert lines(october)["Carry-over: sales moved between months"] == "22444.44"
    partial = body(
        "/api/reports/income-expenses/?from=2026-10-05&to=2026-10-31"
    )  # not a whole month
    assert lines(partial)["Carry-over: sales moved between months"] == "0.00"


def test_cost_per_box_and_margin(carry_world) -> None:  # type: ignore[no-untyped-def]
    row = body("/api/reports/cost-per-box/?from=2026-10-01&to=2026-11-30")["rows"][0]
    # no stock entered: expenses 16,800 (net of the 100 returned) over 18 Boxes
    assert (row["eggs"], row["boxes"], row["expenses"]) == (6480, "18.00", "16800.00")
    assert row["cost"] == "933.33" and row["rate"] == "4122.22" and row["margin"] == "3188.89"
    enter_both(carry_world)
    row = body("/api/reports/cost-per-box/?from=2026-10-01&to=2026-11-30")["rows"][0]
    assert row["expenses"] == "14200.00" and row["cost"] == "788.89"  # feed left in store comes off
    assert row["margin"] == "3333.33"


def test_cost_per_box_with_no_eggs_is_blank_not_an_error(carry_world) -> None:  # type: ignore[no-untyped-def]
    row = body("/api/reports/cost-per-box/?from=2026-01-01&to=2026-01-31")["rows"][0]
    assert row["cost"] is None and row["margin"] is None and row["eggs"] == 0


def test_stock_of_one_farm_never_reaches_another(carry_world, farm_b: Farm) -> None:  # type: ignore[no-untyped-def]
    make_member(farm_b, "boss-b", role="owner")
    with farm_context(farm_b):
        apply_starter_template()
        theirs = Item.objects.get(name="L1").pk
    enter_both(carry_world)
    # Farm B cannot name Farm A's egg item (ids come from one sequence per table)
    mine = str(carry_world["l1"])
    r = put("boss-b", {"month": "2026-10", "eggs": {mine: 5}}, B)
    assert r.status_code == 400
    assert put("boss-b", {"month": "2026-10", "eggs": {str(theirs): 7}}, B).status_code == 200
    b = fetch(f"{URL}?month=2026-10", "boss-b", B).json()
    assert [s["quantity"] for s in b["stock"] if s["item_id"] == theirs] == [7]
    a = body(f"{URL}?month=2026-10")
    assert [s["quantity"] for s in a["stock"] if s["item_id"] == int(mine)] == [2000]


@pytest.mark.parametrize(
    "path",
    [
        "carry-over/?month=2026-10",
        "income-expenses/?from=2026-10-01&to=2026-11-30",
        "cost-per-box/?from=2026-10-01&to=2026-11-30",
    ],
)
def test_csv_and_other_methods(carry_world, path: str) -> None:  # type: ignore[no-untyped-def]
    sep = "&" if "?" in path else "?"
    r = fetch(f"/api/reports/{path}{sep}as=csv")
    assert r.status_code == 200 and r["Content-Type"].startswith("text/csv")
    assert login(A, "owner").post(f"/api/reports/{path}", HTTP_HOST=A).status_code == 405


def test_the_database_refuses_stock_that_names_another_farms_item(
    carry_world, farm, farm_b: Farm, owner, superuser_conn
) -> None:  # type: ignore[no-untyped-def]
    import psycopg

    with farm_context(farm_b):
        apply_starter_template()
        theirs = Item.objects.get(name="L1").pk
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        superuser_conn.execute(
            "INSERT INTO reports_leftoverstock "
            "(farm_id, month, item_id, quantity, unit_cost, entered_by_id, entered_at) "
            "VALUES (%s, '2026-10-01', %s, 5, NULL, %s, now())",
            [farm.pk, theirs, owner.pk],
        )
    superuser_conn.rollback()
