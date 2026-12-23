"""M6a: sales reports (FR-RP2, RP3, RP8, RP13), CSV, filters, approved-only, read-only."""

from __future__ import annotations

import pytest

from apps.approvals import services as approvals
from apps.audit.models import AuditEvent
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.ledger.models import JournalEntry
from apps.masters import services as masters
from tests.conftest import make_member
from tests.reports.helpers import (
    D1,
    D2,
    A,
    B,
    egg,
    feed,
    get,
    invoice,
    login,
    pay,
    ret,
)

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]


@pytest.fixture
def world(farm: Farm, owner, admin):  # type: ignore[no-untyped-def]
    """Hand-countable books. Ali: invoice 12,175 less 175 discount, a 1-Box return, pays 20,000
    and is refunded 1,000. Bina: one 10-Box invoice. A pending and a reversed invoice exist too
    and must never be counted."""
    with farm_context(farm):
        ali = masters.create_customer(actor=admin, name="Ali")
        bina = masters.create_customer(actor=admin, name="Bina")
        # L1 1 Box 6 Trays = 540 eggs = 6,000; L4 2 Trays 15 Eggs = 75 eggs = 625; Feed 5,550
        i1 = invoice(
            admin,
            owner,
            ali,
            [egg(box=1, tray=6), egg("L4", "3000.00", tray=2, egg=15), feed()],
            D1,
            discount="175.00",
        )
        invoice(admin, owner, bina, [egg(rate="4200.00", box=10)], D2)
        invoice(admin, owner, bina, [egg(box=99)], D2, approve=False)  # pending
        gone = invoice(admin, owner, bina, [egg(rate="5000.00", box=1)], D2)
        approvals.reverse(gone, actor=owner, reason="entered twice")
        ret(admin, owner, i1, [egg(box=1)], D2)  # 1 Box back at 4000
        pay(admin, owner, ali, "20000.00", D2)
        from apps.payments import services as payments
        from tests.reports.helpers import cash

        approvals.approve(
            payments.create_refund(
                actor=admin,
                customer_id=ali.pk,
                financial_account_id=cash().pk,
                amount="1000.00",
                doc_date=D2,
            ),
            actor=owner,
        )
    return farm


def fetch(owner_name: str, path: str, host: str = A):  # type: ignore[no-untyped-def]
    return get(login(host, owner_name), path, host)


def rows(r):  # type: ignore[no-untyped-def]
    assert r.status_code == 200, r.content
    return r.json()


def test_daily_sales_counts_only_approved_net_of_returns(world, owner) -> None:  # type: ignore[no-untyped-def]
    body = rows(fetch("owner", "/api/reports/daily-sales/?from=2026-11-01&to=2026-11-30"))
    by_day = {r["date"]: r for r in body["rows"]}
    assert set(by_day) == {"2026-11-05", "2026-11-06"}
    d1, d2 = by_day["2026-11-05"], by_day["2026-11-06"]
    assert (d1["invoices"], d1["eggs_sold"], d1["gross"], d1["discount"], d1["net"]) == (
        1,
        615,
        "12175.00",
        "175.00",
        "12000.00",
    )
    # the pending and the reversed invoice are not counted; the return is on its own date
    assert (d2["invoices"], d2["eggs_sold"], d2["gross"], d2["returns"], d2["net"]) == (
        1,
        3600,
        "42000.00",
        "4000.00",
        "38000.00",
    )
    assert d2["eggs_returned"] == 360
    t = body["totals"]
    assert (t["invoices"], t["gross"], t["discount"], t["returns"], t["net"]) == (
        2,
        "54175.00",
        "175.00",
        "4000.00",
        "50000.00",
    )
    assert body["period"] == {"from": "2026-11-01", "to": "2026-11-30"}
    assert body["farm"] == "Farm A" and body["basis"]


def test_the_period_filter_is_inclusive_and_can_be_one_day(world, owner) -> None:  # type: ignore[no-untyped-def]
    body = rows(fetch("owner", "/api/reports/daily-sales/?from=2026-11-06&to=2026-11-06"))
    assert [r["date"] for r in body["rows"]] == ["2026-11-06"]
    empty = rows(fetch("owner", "/api/reports/daily-sales/?from=2026-12-01&to=2026-12-31"))
    assert empty["rows"] == [] and empty["totals"]["net"] == "0.00"


@pytest.mark.parametrize(
    "query", ["from=banana", "to=2026-13-01", "from=2026-11-10&to=2026-11-01", "as=xml"]
)
def test_bad_filters_are_a_400(world, owner, query: str) -> None:  # type: ignore[no-untyped-def]
    assert fetch("owner", f"/api/reports/daily-sales/?{query}").status_code == 400


def test_no_filter_means_this_month_and_works(world, owner) -> None:  # type: ignore[no-untyped-def]
    body = rows(fetch("owner", "/api/reports/daily-sales/"))
    assert body["period"]["from"].endswith("-01")


def test_eggs_by_category_in_boxes_trays_and_eggs(world, owner) -> None:  # type: ignore[no-untyped-def]
    body = rows(fetch("owner", "/api/reports/eggs-by-category/?from=2026-11-01&to=2026-11-30"))
    by = {r["item"]: r for r in body["rows"]}
    assert [r["item"] for r in body["rows"]] == ["L1", "L4", "Feed Bags"]
    l1 = by["L1"]  # 432 + 3600 = 4032 eggs = 11 Boxes 6 Trays 0 Eggs
    assert (l1["boxes"], l1["trays"], l1["eggs"], l1["units"], l1["amount"]) == (
        11,
        6,
        0,
        4140,
        "48000.00",
    )
    assert l1["returned_units"] == 360
    l4 = by["L4"]  # 39 eggs
    assert (l4["boxes"], l4["trays"], l4["eggs"], l4["amount"]) == (0, 2, 15, "625.00")
    bags = by["Feed Bags"]
    assert (bags["units"], bags["amount"], bags["boxes"]) == (3, "5550.00", None)
    t = body["totals"]  # eggs only for quantities; every line for the amount
    assert (t["boxes"], t["trays"], t["eggs"], t["units"], t["amount"]) == (
        11,
        8,
        15,
        4215,
        "54175.00",
    )


def test_average_rate_per_box_before_discount_feed_excluded(world, owner) -> None:  # type: ignore[no-untyped-def]
    body = rows(fetch("owner", "/api/reports/average-rate/?from=2026-11-01&to=2026-11-30"))
    by = {r["item"]: r for r in body["rows"]}
    assert set(by) == {"L1", "L4"}
    assert by["L1"]["rate"] == "4173.91"  # 48,000 per 4,140 eggs, per 360
    assert by["L4"]["rate"] == "3000.00"
    assert body["totals"]["rate"] == "4153.02"  # 48,625 per 4,215 eggs
    assert body["totals"]["eggs"] == 4215


def test_sales_by_customer_is_net_of_returns(world, owner) -> None:  # type: ignore[no-untyped-def]
    body = rows(fetch("owner", "/api/reports/sales-by-customer/?from=2026-11-01&to=2026-11-30"))
    assert [r["customer"] for r in body["rows"]] == ["Bina", "Ali"]
    bina, ali = body["rows"]
    assert (bina["gross"], bina["returns"], bina["net"], bina["invoices"]) == (
        "42000.00",
        "0.00",
        "42000.00",
        1,
    )
    assert (ali["gross"], ali["discount"], ali["returns"], ali["net"]) == (
        "12175.00",
        "175.00",
        "4000.00",
        "8000.00",
    )
    assert (ali["eggs_sold"], ali["eggs_returned"]) == (615, 360)
    assert body["totals"]["net"] == "50000.00"


def test_payments_received_by_customer_and_by_account(world, owner) -> None:  # type: ignore[no-untyped-def]
    q = "from=2026-11-01&to=2026-11-30"
    by_cust = rows(fetch("owner", f"/api/reports/payments-received/?{q}"))
    assert [(r["name"], r["received"], r["refunds"], r["net"]) for r in by_cust["rows"]] == [
        ("Ali", "20000.00", "1000.00", "19000.00")
    ]
    by_acc = rows(fetch("owner", f"/api/reports/payments-received/?{q}&group=account"))
    assert by_acc["rows"][0]["name"] == "Farm Cash"
    assert by_acc["totals"]["net"] == "19000.00"
    assert fetch("owner", f"/api/reports/payments-received/?{q}&group=zebra").status_code == 400


def test_csv_has_header_plain_numbers_and_a_totals_row(world, owner) -> None:  # type: ignore[no-untyped-def]
    r = fetch("owner", "/api/reports/daily-sales/?from=2026-11-01&to=2026-11-30&as=csv")
    assert r.status_code == 200 and r["Content-Type"].startswith("text/csv")
    assert 'filename="daily-sales.csv"' in r["Content-Disposition"]
    lines = r.content.decode().splitlines()
    assert lines[0].startswith("Date,Invoices,Eggs sold")
    assert lines[1].startswith("2026-11-05,1,615,0,12175.00,175.00,0.00,12000.00")
    assert lines[-1].startswith("Total,2,4215,360,54175.00,175.00,4000.00,50000.00")


def test_csv_neutralises_spreadsheet_formulas(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        evil = masters.create_customer(actor=admin, name='=HYPERLINK("http://x","hi")')
        invoice(admin, owner, evil, [egg(box=1)], D1)
    r = fetch("owner", "/api/reports/sales-by-customer/?from=2026-11-01&to=2026-11-30&as=csv")
    text = r.content.decode()
    assert "'=HYPERLINK" in text
    assert "\n=HYPERLINK" not in text and ",=HYPERLINK" not in text


def test_reports_are_for_farm_staff_only(world, farm, owner) -> None:  # type: ignore[no-untyped-def]
    from django.test import Client

    anon = Client().get("/api/reports/daily-sales/", HTTP_HOST=A)
    assert anon.status_code in (401, 403)
    assert Client().post("/api/reports/daily-sales/", HTTP_HOST=A).status_code in (401, 403, 405)
    assert (
        login(A, "owner").post("/api/reports/daily-sales/", HTTP_HOST=A).status_code == 405
    )  # read-only


def test_a_report_writes_nothing(world, owner) -> None:  # type: ignore[no-untyped-def]
    with farm_context(world):
        before = (JournalEntry.objects.count(), AuditEvent.objects.count())
    for path in ("daily-sales", "eggs-by-category", "average-rate", "sales-by-customer"):
        fetch("owner", f"/api/reports/{path}/?from=2026-11-01&to=2026-11-30")
        fetch("owner", f"/api/reports/{path}/?from=2026-11-01&to=2026-11-30&as=csv")
    with farm_context(world):
        assert (JournalEntry.objects.count(), AuditEvent.objects.count()) == before


def test_another_farms_rows_never_appear(world, owner, farm_b: Farm) -> None:  # type: ignore[no-untyped-def]
    owner_b = make_member(farm_b, "boss-b", role="owner")
    admin_b = make_member(farm_b, "adm-b", role="admin")
    with farm_context(farm_b):
        apply_starter_template()
        zed = masters.create_customer(actor=admin_b, name="Zed of Farm B")
        from tests.reports.helpers import invoice as inv

        inv(admin_b, owner_b, zed, [egg(rate="9999.00", box=7)], D1)
    q = "from=2026-11-01&to=2026-11-30"
    for path in ("daily-sales", "eggs-by-category", "average-rate", "sales-by-customer"):
        text = fetch("owner", f"/api/reports/{path}/?{q}").content.decode()
        assert "Zed" not in text and "9999" not in text
    mine = rows(fetch("owner", f"/api/reports/daily-sales/?{q}"))
    assert mine["totals"]["gross"] == "54175.00"
    theirs = rows(fetch("boss-b", f"/api/reports/daily-sales/?{q}", B))
    assert theirs["totals"]["gross"] == "69993.00" and theirs["totals"]["invoices"] == 1
    assert theirs["farm"] == "Farm B"
