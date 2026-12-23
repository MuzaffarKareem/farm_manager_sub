"""Customer statement (FR-C4): opening, running balance, closing; reversals shown; isolated."""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.test import Client

from apps.approvals import services as approvals
from apps.cash.models import FinancialAccount
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.ledger.selectors import customer_statement
from apps.masters import services as masters
from apps.masters.models import Item
from apps.payments import services as pay_services
from apps.sales import services as sales
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
D = Decimal


def day(n: int) -> datetime.date:
    return datetime.date(2026, 11, n)


@pytest.fixture
def world(farm_a: Farm):  # type: ignore[no-untyped-def]
    owner = make_member(farm_a, "owner", role="owner")
    with farm_context(farm_a):
        apply_starter_template()
        c = masters.create_customer(actor=owner, name="Ali")
        item = Item.objects.get(name="L1").pk
        cash = FinancialAccount.objects.get(kind="farm_cash").pk
        approvals.approve(
            sales.create_opening_balance(
                actor=owner, customer_id=c.pk, doc_date=day(1), amount="50.00"
            ),
            actor=owner,
        )
        inv = approvals.approve(
            sales.create_invoice(
                actor=owner,
                customer_id=c.pk,
                doc_date=day(3),
                lines=[{"item_id": item, "rate": "100.00", "parts": {"box": 2}}],
            ),
            actor=owner,
        )
        pay = approvals.approve(
            pay_services.create_payment(
                actor=owner,
                customer_id=c.pk,
                financial_account_id=cash,
                amount="120.00",
                doc_date=day(5),
            ),
            actor=owner,
        )
        approvals.reverse(pay, actor=owner, reason="bounced")
    return owner, c, inv


def test_statement_runs_from_opening_to_closing(farm_a: Farm, world) -> None:  # type: ignore[no-untyped-def]
    _, c, _ = world
    with farm_context(farm_a):
        s = customer_statement(c.pk, None, None)
        assert (
            s["opening"] == "0.00" and s["closing"] == "250.00"
        )  # 50 + 200 - 120 + 120... see rows
        assert [(r["source_type"], r["balance"]) for r in s["rows"]] == [  # type: ignore[attr-defined]
            ("OB", "50.00"),
            ("INV", "250.00"),
            ("PAY", "130.00"),
            ("PAY", "250.00"),
        ]


def test_a_period_starts_from_the_balance_before_it(farm_a: Farm, world) -> None:  # type: ignore[no-untyped-def]
    _, c, _ = world
    with farm_context(farm_a):
        s = customer_statement(c.pk, day(3), day(4))
        assert s["opening"] == "50.00" and s["closing"] == "250.00"
        assert [r["source_type"] for r in s["rows"]] == ["INV"]  # type: ignore[attr-defined]
        full = customer_statement(c.pk, None, None)["rows"]
        assert [r["is_reversal"] for r in full] == [False, False, False, True]  # type: ignore[attr-defined]
        later = customer_statement(c.pk, day(20), None)
        assert later["opening"] == later["closing"] == "250.00" and later["rows"] == []


def test_statement_closing_equals_the_ledger_balance(farm_a: Farm, world) -> None:  # type: ignore[no-untyped-def]
    from apps.ledger.selectors import customer_balance

    _, c, _ = world
    with farm_context(farm_a):
        assert D(str(customer_statement(c.pk, None, None)["closing"])) == customer_balance(c.pk)


def test_statement_api_and_other_farm_404(farm_a: Farm, farm_b: Farm, world) -> None:  # type: ignore[no-untyped-def]
    _, c, _ = world
    make_member(farm_b, "boss-b", role="owner")

    def login(host: str, user: str) -> Client:
        cl = Client()
        cl.post(
            "/api/auth/login/",
            {"username": user, "password": "correct-horse-1"},
            content_type="application/json",
            HTTP_HOST=host,
        )
        return cl

    a = login("farm-a.localhost", "owner")
    r = a.get(
        f"/api/masters/customers/{c.pk}/statement/?from=2026-11-03", HTTP_HOST="farm-a.localhost"
    )
    assert (
        r.status_code == 200
        and r.json()["opening"] == "50.00"
        and r.json()["customer"]["name"] == "Ali"
    )
    assert (
        a.get(
            f"/api/masters/customers/{c.pk}/statement/?from=nope", HTTP_HOST="farm-a.localhost"
        ).status_code
        == 400
    )
    b = login("farm-b.localhost", "boss-b")
    assert (
        b.get(f"/api/masters/customers/{c.pk}/statement/", HTTP_HOST="farm-b.localhost").status_code
        == 404
    )
    listing = a.get("/api/masters/customers/", HTTP_HOST="farm-a.localhost").json()
    ali = next(x for x in listing if x["name"] == "Ali")
    assert ali["balance"] == "250.00" and ali["credit"] == "0.00"
