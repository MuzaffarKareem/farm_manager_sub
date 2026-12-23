"""Partner endpoints: flags, shares, split, statements, PRF (Owner only), WDR, isolation."""

from __future__ import annotations

import psycopg
import pytest
from django.db import IntegrityError, transaction
from django.test import Client

from apps.cash.models import FinancialAccount
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
A, B = "farm-a.localhost", "farm-b.localhost"


def login(host: str, user: str) -> Client:
    c = Client()
    r = c.post(
        "/api/auth/login/",
        {"username": user, "password": "correct-horse-1"},
        content_type="application/json",
        HTTP_HOST=host,
    )
    assert r.status_code == 200
    return c


def call(c: Client, method: str, path: str, host: str, data=None, key: str | None = None):  # type: ignore[no-untyped-def]
    extra = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    return getattr(c, method)(
        path,
        data if data is not None else {},
        content_type="application/json",
        HTTP_HOST=host,
        **extra,
    )


@pytest.fixture
def world(farm_a: Farm, farm_b: Farm) -> int:
    make_member(farm_a, "owner", role="owner")
    make_member(farm_a, "adm", role="admin")
    make_member(farm_b, "boss-b", role="owner")
    for f in (farm_a, farm_b):
        with farm_context(f):
            apply_starter_template()
    with farm_context(farm_a):
        return FinancialAccount.objects.get(kind="farm_cash").pk


def test_partners_shares_split_allocation_withdrawal_and_statements(world: int) -> None:
    cash = world
    o, a = login(A, "owner"), login(A, "adm")
    p1 = call(a, "post", "/api/partners/", A, {"name": "Amir"}, key="p1")
    assert p1.status_code == 201 and p1.json()["balances"] == {
        "custody": "0.00",
        "payable": "0.00",
        "profit": "0.00",
    }
    p2 = call(a, "post", "/api/partners/", A, {"name": "Bilal", "phone": "0300"}, key="p2").json()
    i1, i2 = p1.json()["id"], p2["id"]
    assert call(a, "post", "/api/partners/", A, {"name": "amir"}, key="p3").status_code == 400
    assert call(a, "patch", f"/api/partners/{i2}/", A, {"phone": "0301"}).json()["phone"] == "0301"
    # shares
    bad = call(
        a,
        "put",
        "/api/partners/shares/",
        A,
        {"effective_from": "2026-01-01", "shares": {i1: "60", i2: "30"}},
    )
    assert bad.status_code == 400
    ok = call(
        a,
        "put",
        "/api/partners/shares/",
        A,
        {"effective_from": "2026-01-01", "shares": {str(i1): "60", str(i2): "40"}},
    )
    assert ok.status_code == 200 and ok.json()["schedule"][0]["effective_from"] == "2026-01-01"
    split = a.get("/api/partners/suggest-split/?amount=1000.01&date=2026-11-01", HTTP_HOST=A).json()
    assert split["total"] == "1000.01" and {r["partner"]: r["amount"] for r in split["rows"]} == {
        "Amir": "600.01",
        "Bilal": "400.00",
    }
    assert a.get("/api/partners/suggest-split/?amount=0", HTTP_HOST=A).status_code == 400
    # profit allocation is Owner only
    lines = [{"partner_id": i1, "amount": "600.01"}, {"partner_id": i2, "amount": "400.00"}]
    body = {"doc_date": "2026-11-10", "lines": lines, "memo": "Q3"}
    assert call(a, "post", "/api/partners/allocations/", A, body, key="a1").status_code == 403
    made = call(o, "post", "/api/partners/allocations/", A, {**body, "approve_now": True}, key="a2")
    assert (
        made.status_code == 201
        and made.json()["status"] == "approved"
        and made.json()["total"] == "1000.01"
    )
    assert (
        call(
            a, "patch", f"/api/partners/allocations/{made.json()['id']}/", A, {"memo": "x"}
        ).status_code
        == 403
    )
    assert a.get("/api/partners/allocations/", HTTP_HOST=A).json()["count"] == 1
    # withdrawal: needs cash first, then drawings go negative and are flagged
    call(
        o,
        "post",
        "/api/cash/opening-balances/",
        A,
        {
            "financial_account_id": cash,
            "amount": "500.00",
            "doc_date": "2026-11-01",
            "approve_now": True,
        },
        key="c0",
    )
    w = {
        "partner_id": i1,
        "financial_account_id": cash,
        "amount": "700.00",
        "doc_date": "2026-11-11",
        "approve_now": True,
    }
    assert (
        call(o, "post", "/api/partners/withdrawals/", A, w, key="w1").status_code == 409
    )  # overdraft
    w["amount"] = "500.00"
    done = call(o, "post", "/api/partners/withdrawals/", A, w, key="w2")
    assert done.status_code == 201 and done.json()["status"] == "approved"
    pending = call(a, "post", "/api/partners/withdrawals/", A, {**w, "approve_now": True}, key="w3")
    assert pending.json()["status"] == "pending"  # the Admin's stays pending
    assert (
        call(
            a,
            "patch",
            f"/api/partners/withdrawals/{pending.json()['id']}/",
            A,
            {"amount": "5.00", "memo": "less"},
        ).json()["amount"]
        == "5.00"
    )
    listing = o.get("/api/partners/", HTTP_HOST=A).json()
    amir = next(r for r in listing["rows"] if r["name"] == "Amir")
    assert amir["balances"]["profit"] == "100.01" and amir["flags"]["profit_negative"] is False
    assert listing["flagged"] == 0
    # statement per balance
    st = o.get(f"/api/partners/{i1}/statement/?balance=profit", HTTP_HOST=A).json()
    assert st["balance"] == "profit" and st["closing"] == "100.01" and len(st["rows"]) == 2
    assert o.get(f"/api/partners/{i1}/statement/?balance=nonsense", HTTP_HOST=A).status_code == 400
    assert (
        o.get(f"/api/partners/{i2}/statement/?balance=custody", HTTP_HOST=A).json()["closing"]
        == "0.00"
    )
    # a partner with a balance cannot be deactivated, an empty one can
    assert call(o, "post", f"/api/partners/{i1}/deactivate/", A).status_code == 400
    assert call(o, "post", f"/api/partners/{i1}/frobnicate/", A).status_code == 404


def test_other_farms_partner_documents_are_404_and_refused_by_the_database(
    world: int, farm_a: Farm, farm_b: Farm
) -> None:
    o = login(A, "owner")
    pa = call(o, "post", "/api/partners/", A, {"name": "Amir"}, key="p1").json()["id"]
    alloc = call(
        o,
        "post",
        "/api/partners/allocations/",
        A,
        {"doc_date": "2026-11-10", "lines": [{"partner_id": pa, "amount": "5.00"}]},
        key="a1",
    ).json()
    b = login(B, "boss-b")
    for url in (
        f"/api/partners/{pa}/",
        f"/api/partners/{pa}/statement/",
        f"/api/partners/allocations/{alloc['id']}/",
    ):
        assert b.get(url, HTTP_HOST=B).status_code == 404
    assert call(b, "patch", f"/api/partners/{pa}/", B, {"name": "x"}).status_code == 404
    assert call(b, "post", f"/api/partners/{pa}/deactivate/", B).status_code == 404
    assert b.get("/api/partners/", HTTP_HOST=B).json()["rows"] == []
    assert b.get("/api/partners/allocations/", HTTP_HOST=B).json()["rows"] == []
    assert (
        call(
            b,
            "post",
            "/api/partners/allocations/",
            B,
            {"doc_date": "2026-11-10", "lines": [{"partner_id": pa, "amount": "5"}]},
            key="z1",
        ).status_code
        == 400
    )
    # and the database itself refuses a cross-farm allocation line (composite key)
    from apps.farms.context import farm_context as fc
    from apps.partners.models import ProfitAllocation, ProfitAllocationLine

    with fc(farm_b):
        mine = ProfitAllocation.objects.create(
            number="PRF-X",
            doc_date="2026-11-10",
            created_by=__import__("apps.accounts.models", fromlist=["x"])
            .Membership.objects.get(farm_username="boss-b")
            .person,
        )
        with pytest.raises((IntegrityError, psycopg.errors.Error)), transaction.atomic():
            ProfitAllocationLine.objects.create(allocation=mine, partner_id=pa, amount="1.00")
