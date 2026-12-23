"""M6e: the dashboard (FR-RP1). Every tile equals the report behind it."""

from __future__ import annotations

import datetime
import json
from decimal import Decimal

import pytest

from apps.farms.context import farm_context
from apps.masters import services as masters
from apps.masters.models import Item
from apps.reports import dashboard
from tests.reports.helpers import A, B, egg, get, invoice, login

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
d = datetime.date
NOV = "period=custom&from=2026-11-01&to=2026-11-30&as_of=2026-11-30"


def dash(query: str = NOV, user: str = "owner", host: str = A):  # type: ignore[no-untyped-def]
    return get(login(host, user), f"/api/reports/dashboard/?{query}", host)


def report(path: str):  # type: ignore[no-untyped-def]
    r = get(login(A, "owner"), f"/api/reports/{path}", A)
    assert r.status_code == 200, r.content
    return r.json()


def test_the_periods_resolve_to_the_right_days() -> None:
    wed = d(2026, 11, 18)  # a Wednesday
    assert dashboard.resolve("today", wed, None, None) == (wed, wed)
    assert dashboard.resolve("week", wed, None, None) == (d(2026, 11, 16), wed)  # Monday
    assert dashboard.resolve("month", wed, None, None) == (d(2026, 11, 1), wed)
    assert dashboard.resolve("last_month", wed, None, None) == (d(2026, 10, 1), d(2026, 10, 31))
    assert dashboard.resolve("last_month", d(2026, 1, 5), None, None) == (
        d(2025, 12, 1),
        d(2025, 12, 31),
    )
    assert dashboard.resolve("custom", wed, d(2026, 1, 1), d(2026, 1, 9)) == (
        d(2026, 1, 1),
        d(2026, 1, 9),
    )


def test_same_days_last_month_clamps_to_the_last_day() -> None:
    assert dashboard.same_days_last_month((d(2026, 3, 29), d(2026, 3, 31))) == (
        d(2026, 2, 28),
        d(2026, 2, 28),
    )
    assert dashboard.same_days_last_month((d(2026, 1, 1), d(2026, 1, 10))) == (
        d(2025, 12, 1),
        d(2025, 12, 10),
    )


@pytest.mark.parametrize(
    "query",
    [
        "period=nope",
        "period=custom",
        "period=custom&from=2026-11-05&to=2026-11-01",
        "period=custom&from=bad&to=2026-11-01",
        "as_of=bad",
    ],
)
def test_bad_periods_are_refused(money_world, query: str) -> None:  # type: ignore[no-untyped-def]
    assert dash(query).status_code == 400


def test_tiles_equal_the_reports_they_summarise(money_world) -> None:  # type: ignore[no-untyped-def]
    got = dash().json()
    span = "from=2026-11-01&to=2026-11-30"
    assert got["tiles"]["sales"]["value"] == report(f"daily-sales/?{span}")["totals"]["net"]
    assert (
        got["tiles"]["collected"]["value"]
        == report(f"payments-received/?{span}")["totals"]["received"]
    )
    assert (
        got["tiles"]["result"]["value"]
        == f"{Decimal(report(f'income-expenses/?{span}')['result']):.2f}"
    )
    ms = report(f"monthly-summary/?{span}")["rows"][0]
    assert got["tiles"]["expenses"]["value"] == ms["expenses"]
    assert got["tiles"]["sales"]["value"] == ms["sales"]
    box = report(f"cost-per-box/?{span}")["rows"][0]
    assert got["per_box"]["cost"] == box["cost"] and got["per_box"]["margin"] == box["margin"]
    assert got["per_box"]["rate"] == report(f"average-rate/?{span}")["totals"]["rate"]


def test_daily_bars_add_up_to_the_tiles_and_cover_every_day(money_world) -> None:  # type: ignore[no-untyped-def]
    got = dash().json()
    assert len(got["daily"]) == 30 and got["daily"][0]["date"] == "2026-11-01"
    assert sum(Decimal(x["sales"]) for x in got["daily"]) == Decimal(got["tiles"]["sales"]["value"])
    assert sum(Decimal(x["expenses"]) for x in got["daily"]) == Decimal(
        got["tiles"]["expenses"]["value"]
    )


def test_money_per_account_matches_the_trial_balance(money_world) -> None:  # type: ignore[no-untyped-def]
    got = dash().json()
    total = sum(Decimal(a["balance"]) for a in got["accounts"])
    tb = {r["code"]: r for r in report("trial-balance/?as_of=2026-11-30")["rows"]}
    ledger = sum(
        Decimal(tb[c]["debit"]) - Decimal(tb[c]["credit"])
        for c in tb
        if c.startswith("10") or c.startswith("11") or c == "1300"
    )
    assert any(a["kind"] == "custody" for a in got["accounts"])
    assert total == ledger
    check = report("money-check/?as_of=2026-11-30")
    assert check["ok"] is True


def test_change_against_the_same_days_last_month(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        ali = masters.create_customer(actor=admin, name="Ali")
        invoice(admin, owner, ali, [egg(box=2)], d(2026, 10, 10))  # 8,000
        invoice(admin, owner, ali, [egg(box=3)], d(2026, 11, 10))  # 12,000
    t = dash("period=custom&from=2026-11-01&to=2026-11-30&as_of=2026-11-30").json()
    assert t["compared_with"] == {"from": "2026-10-01", "to": "2026-10-30"}
    assert t["tiles"]["sales"] == {
        "value": "12000.00",
        "last_month": "8000.00",
        "change_percent": "50.0",
    }
    assert t["tiles"]["expenses"]["change_percent"] is None  # nothing last month to compare with


def test_sales_by_category_and_latest_entries(money_world) -> None:  # type: ignore[no-untyped-def]
    got = dash().json()
    assert [(c["item"], c["boxes"], c["amount"]) for c in got["categories"]][0][0] == "L1"
    assert len(got["latest"]) == 10
    stamps = [x["number"] for x in got["latest"]]
    assert len(set(stamps)) == 10


def test_needs_attention(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        ali = masters.create_customer(actor=admin, name="Ali", credit_limit="1000.00")
        invoice(admin, owner, ali, [egg(box=1)], d(2026, 8, 1))  # 4,000, owing over 60 days
        invoice(admin, owner, ali, [egg(box=1)], d(2026, 11, 10), approve=False)  # waiting
    items = {x["key"]: x for x in dash("period=month&as_of=2026-11-30").json()["attention"]}
    assert items["waiting"]["count"] == 1
    assert items["over_limit"]["names"] == ["Ali"]
    assert items["owing_old"]["count"] == 1 and items["owing_old"]["amount"] == "4000.00"
    assert items["leftover_stock"]["count"] == 1 and items["leftover_stock"]["month"] == "2026-10"
    with farm_context(farm):
        l1 = Item.objects.get(name="L1").pk
    put = login(A, "owner").put(
        "/api/reports/carry-over/",
        json.dumps({"month": "2026-10", "eggs": {str(l1): 0}}),
        content_type="application/json",
        HTTP_HOST=A,
    )
    assert put.status_code == 200
    again = {x["key"]: x for x in dash("period=month&as_of=2026-11-30").json()["attention"]}
    assert again["leftover_stock"]["count"] == 0  # entered, even when nothing was left


def test_an_admin_can_read_it_and_a_partner_or_stranger_cannot(money_world) -> None:  # type: ignore[no-untyped-def]
    assert dash(user="adm").status_code == 200
    assert login(A, "owner").post("/api/reports/dashboard/", HTTP_HOST=A).status_code == 405
    assert get(login(A, "owner"), "/api/reports/dashboard/", B).status_code in (403, 404)


def test_another_farms_data_never_shows(money_world, farm_b) -> None:  # type: ignore[no-untyped-def]
    from apps.farms.starter import apply_starter_template
    from tests.conftest import make_member

    make_member(farm_b, "boss-b", role="owner")
    with farm_context(farm_b):
        apply_starter_template()
    got = dash(user="boss-b", host=B).json()
    assert got["tiles"]["sales"]["value"] == "0.00" and got["categories"] == []
    assert [a["balance"] for a in got["accounts"]] == ["0.00"] * len(got["accounts"])
    assert got["latest"] == [] and got["attention"][0]["count"] == 0
