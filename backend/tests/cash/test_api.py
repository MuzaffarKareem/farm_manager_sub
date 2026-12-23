"""Cash documents over HTTP: idempotency, Owner approve-now, edit, counts, settle custody."""

from __future__ import annotations

import pytest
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
def world(farm_a: Farm, farm_b: Farm):  # type: ignore[no-untyped-def]
    make_member(farm_a, "owner", role="owner")
    make_member(farm_a, "adm", role="admin")
    make_member(farm_b, "boss-b", role="owner")
    for f in (farm_a, farm_b):
        with farm_context(f):
            apply_starter_template()
    with farm_context(farm_a):
        return FinancialAccount.objects.get(kind="farm_cash").pk


def test_opening_balance_transfer_and_owner_approval(world) -> None:  # type: ignore[no-untyped-def]
    cash = world
    owner, adm = login(A, "owner"), login(A, "adm")
    bank = call(adm, "post", "/api/cash/accounts/", A, {"name": "HBL"}).json()["id"]
    body = {"financial_account_id": cash, "amount": "500.00", "doc_date": "2026-11-05"}
    assert (
        call(adm, "post", "/api/cash/opening-balances/", A, body).status_code == 400
    )  # key needed
    cob = call(adm, "post", "/api/cash/opening-balances/", A, body, key="c1")
    assert (
        cob.status_code == 201
        and cob.json()["number"] == "COB-20261105-001"
        and cob.json()["status"] == "pending"
    )
    assert (
        call(adm, "post", "/api/cash/opening-balances/", A, body, key="c1").json() == cob.json()
    )  # replay
    assert (
        call(owner, "post", f"/api/approvals/COB/{cob.json()['id']}/approve/", A).status_code == 200
    )
    t = {
        "from_account_id": cash,
        "to_account_id": bank,
        "amount": "200.00",
        "doc_date": "2026-11-06",
    }
    done = call(owner, "post", "/api/cash/transfers/", A, {**t, "approve_now": True}, key="t1")
    assert done.status_code == 201 and done.json()["status"] == "approved"
    asked = call(adm, "post", "/api/cash/transfers/", A, {**t, "approve_now": True}, key="t2")
    assert asked.json()["status"] == "pending"  # an Admin cannot approve by flag
    accounts = {a["id"]: a["balance"] for a in owner.get("/api/cash/accounts/", HTTP_HOST=A).json()}
    assert accounts[cash] == "300.00" and accounts[bank] == "200.00"


def test_overdraft_is_a_409_with_a_message_and_the_document_stays_pending(world) -> None:  # type: ignore[no-untyped-def]
    cash = world
    owner, adm = login(A, "owner"), login(A, "adm")
    bank = call(adm, "post", "/api/cash/accounts/", A, {"name": "HBL"}).json()["id"]
    t = call(
        adm,
        "post",
        "/api/cash/transfers/",
        A,
        {
            "from_account_id": cash,
            "to_account_id": bank,
            "amount": "1.00",
            "doc_date": "2026-11-06",
        },
        key="o1",
    ).json()
    r = call(owner, "post", f"/api/approvals/TRF/{t['id']}/approve/", A)
    assert r.status_code == 409 and "Farm Cash holds 0.00" in r.json()["detail"]
    assert call(owner, "get", f"/api/cash/transfers/{t['id']}/", A).json()["status"] == "pending"
    created = call(
        owner,
        "post",
        "/api/cash/transfers/",
        A,
        {
            "from_account_id": cash,
            "to_account_id": bank,
            "amount": "1.00",
            "doc_date": "2026-11-06",
            "approve_now": True,
        },
        key="o2",
    )
    assert created.status_code == 409  # create-and-approve is refused too, and nothing is saved
    assert owner.get("/api/cash/transfers/", HTTP_HOST=A).json()["count"] == 1


def test_validation_filters_and_editing(world) -> None:  # type: ignore[no-untyped-def]
    cash = world
    adm = login(A, "adm")
    bad = call(
        adm,
        "post",
        "/api/cash/transfers/",
        A,
        {"from_account_id": cash, "to_account_id": cash, "amount": "1", "doc_date": "2026-11-06"},
        key="v1",
    )
    assert bad.status_code == 400
    assert (
        call(
            adm,
            "post",
            "/api/cash/adjustments/",
            A,
            {
                "financial_account_id": cash,
                "direction": "over",
                "amount": "5.00",
                "doc_date": "nope",
            },
            key="v2",
        ).status_code
        == 400
    )
    adj = call(
        adm,
        "post",
        "/api/cash/adjustments/",
        A,
        {
            "financial_account_id": cash,
            "direction": "over",
            "amount": "5.00",
            "doc_date": "2026-11-06",
        },
        key="v3",
    ).json()
    edited = call(
        adm,
        "patch",
        f"/api/cash/adjustments/{adj['id']}/",
        A,
        {"amount": "7.50", "direction": "short", "memo": "recount"},
    )
    assert (
        edited.status_code == 200
        and edited.json()["amount"] == "7.50"
        and edited.json()["direction"] == "short"
    )
    lst = adm.get("/api/cash/adjustments/?from=2026-11-01&to=2026-11-30", HTTP_HOST=A).json()
    assert lst["count"] == 1 and lst["total"] == "7.50"
    assert adm.get("/api/cash/adjustments/?from=2027-01-01", HTTP_HOST=A).json()["rows"] == []


def test_counts_over_http(world) -> None:  # type: ignore[no-untyped-def]
    cash = world
    adm = login(A, "adm")
    made = call(
        adm,
        "post",
        "/api/cash/counts/",
        A,
        {
            "financial_account_id": cash,
            "count_date": "2026-11-06",
            "notes": {"5000": 1, "500": 2},
            "coins": "20.00",
        },
    )
    assert made.status_code == 201
    c = made.json()
    assert (c["counted_total"], c["books_total"], c["difference"]) == ("6020.00", "0.00", "6020.00")
    assert c["notes"] == {"5000": 1, "500": 2}
    assert adm.get(f"/api/cash/counts/{c['id']}/", HTTP_HOST=A).json() == c
    assert len(adm.get("/api/cash/counts/", HTTP_HOST=A).json()) == 1
    assert (
        call(
            adm,
            "post",
            "/api/cash/counts/",
            A,
            {"financial_account_id": cash, "count_date": "2026-11-06", "notes": {"7": 1}},
        ).status_code
        == 400
    )
    assert (
        call(adm, "patch", f"/api/cash/counts/{c['id']}/", A, {"coins": "1"}).status_code == 405
    )  # never edited


def test_settle_custody_over_http(world, farm_a: Farm) -> None:  # type: ignore[no-untyped-def]
    cash = world
    from apps.partners import services as partners

    with farm_context(farm_a):
        from apps.accounts.models import Membership

        actor = Membership.objects.get(farm_username="owner").person
        p = partners.create_partner(actor=actor, name="Bilal")
        custody = FinancialAccount.objects.get(partner=p).pk
    owner = login(A, "owner")
    # the partner spent 40 of the farm's money: custody -40
    call(
        owner,
        "post",
        "/api/cash/transfers/",
        A,
        {
            "from_account_id": custody,
            "to_account_id": cash,
            "amount": "40.00",
            "doc_date": "2026-11-06",
            "approve_now": True,
        },
        key="s0",
    )
    r = call(
        owner,
        "post",
        f"/api/partners/{p.pk}/settle-custody/",
        A,
        {"from_account_id": cash, "doc_date": "2026-11-07"},
        key="s1",
    )
    assert (
        r.status_code == 201
        and r.json()["amount"] == "40.00"
        and r.json()["to_account_id"] == custody
    )
    again = call(
        owner,
        "post",
        f"/api/partners/{p.pk}/settle-custody/",
        A,
        {"from_account_id": cash, "doc_date": "2026-11-07", "approve_now": True},
        key="s2",
    )
    assert again.status_code in (201, 409)  # the first settle is still pending, so 40 is still owed


def test_other_farms_cash_documents_are_404(world) -> None:  # type: ignore[no-untyped-def]
    cash = world
    adm = login(A, "adm")
    t = call(
        adm,
        "post",
        "/api/cash/adjustments/",
        A,
        {
            "financial_account_id": cash,
            "direction": "over",
            "amount": "5.00",
            "doc_date": "2026-11-06",
        },
        key="z1",
    ).json()
    count = call(
        adm,
        "post",
        "/api/cash/counts/",
        A,
        {"financial_account_id": cash, "count_date": "2026-11-06", "notes": {}},
    ).json()
    b = login(B, "boss-b")
    assert b.get(f"/api/cash/adjustments/{t['id']}/", HTTP_HOST=B).status_code == 404
    assert (
        call(b, "patch", f"/api/cash/adjustments/{t['id']}/", B, {"amount": "1"}).status_code == 404
    )
    assert b.get(f"/api/cash/counts/{count['id']}/", HTTP_HOST=B).status_code == 404
    assert b.get("/api/cash/adjustments/", HTTP_HOST=B).json()["rows"] == []
    assert b.get("/api/cash/counts/", HTTP_HOST=B).json() == []
    foreign = call(
        b,
        "post",
        "/api/cash/adjustments/",
        B,
        {
            "financial_account_id": cash,
            "direction": "over",
            "amount": "1.00",
            "doc_date": "2026-11-06",
        },
        key="z2",
    )
    assert foreign.status_code == 400
