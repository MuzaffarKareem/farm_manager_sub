"""Payments API and invoice payment lines through HTTP."""

from __future__ import annotations

import pytest
from django.test import Client

from apps.cash.models import FinancialAccount
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.masters import services as masters
from apps.masters.models import Item
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
A, B = "farm-a.localhost", "farm-b.localhost"


def signed_in(host: str, username: str) -> Client:
    c = Client()
    r = c.post(
        "/api/auth/login/",
        {"username": username, "password": "correct-horse-1"},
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
def setup(farm_a: Farm, farm_b: Farm):  # type: ignore[no-untyped-def]
    make_member(farm_a, "owner", role="owner")
    admin = make_member(farm_a, "adm", role="admin")
    make_member(farm_b, "boss-b", role="owner")
    for f in (farm_a, farm_b):
        with farm_context(f):
            apply_starter_template()
    with farm_context(farm_a):
        cust = masters.create_customer(actor=admin, name="Ali").pk
        item = Item.objects.get(name="L1").pk
        cash = FinancialAccount.objects.get(kind="farm_cash").pk
    return cust, item, cash


def inv(cust: int, item: int, box: int, **extra):  # type: ignore[no-untyped-def]
    return {
        "customer_id": cust,
        "doc_date": "2026-11-05",
        "lines": [{"item_id": item, "rate": "100.00", "parts": {"box": box}}],
        **extra,
    }


def test_payment_create_list_edit_and_idempotency(setup) -> None:  # type: ignore[no-untyped-def]
    cust, _, cash = setup
    c = signed_in(A, "adm")
    body = {
        "customer_id": cust,
        "financial_account_id": cash,
        "amount": "75.50",
        "doc_date": "2026-11-06",
    }
    assert call(c, "post", "/api/payments/", A, body).status_code == 400  # key required
    r = call(c, "post", "/api/payments/", A, body, key="p1")
    assert r.status_code == 201 and r.json()["number"] == "PAY-20261106-001"
    assert call(c, "post", "/api/payments/", A, body, key="p1").json() == r.json()  # replay
    pid = r.json()["id"]
    e = call(c, "patch", f"/api/payments/{pid}/", A, {"amount": "80.00"})
    assert e.status_code == 200 and e.json()["amount"] == "80.00"
    listing = c.get("/api/payments/", HTTP_HOST=A).json()
    assert listing["count"] == 1 and listing["total"] == "80.00"
    assert (
        call(c, "post", "/api/payments/", A, {**body, "amount": "0"}, key="p2").status_code == 400
    )


def test_owner_approves_and_approved_payment_is_locked(setup) -> None:  # type: ignore[no-untyped-def]
    cust, _, cash = setup
    body = {
        "customer_id": cust,
        "financial_account_id": cash,
        "amount": "10.00",
        "doc_date": "2026-11-06",
    }
    pid = call(signed_in(A, "adm"), "post", "/api/payments/", A, body, key="a").json()["id"]
    owner = signed_in(A, "owner")
    assert call(owner, "post", f"/api/approvals/PAY/{pid}/approve/", A).status_code == 200
    assert (
        call(
            signed_in(A, "adm"), "patch", f"/api/payments/{pid}/", A, {"amount": "1.00"}
        ).status_code
        == 409
    )
    done = call(owner, "post", "/api/payments/", A, {**body, "approve_now": True}, key="b").json()
    assert done["status"] == "approved"


def test_preview_endpoint(setup) -> None:  # type: ignore[no-untyped-def]
    cust, item, cash = setup
    owner = signed_in(A, "owner")
    made = call(
        owner, "post", "/api/sales/invoices/", A, inv(cust, item, 3, approve_now=True), key="i"
    ).json()
    r = owner.get(f"/api/payments/preview/?customer={cust}&amount=120.00", HTTP_HOST=A).json()
    assert r["settles"][0]["number"] == made["number"] and r["settles"][0]["due_after"] == "180.00"
    assert (
        owner.get(f"/api/payments/preview/?customer={cust}&amount=x", HTTP_HOST=A).status_code
        == 400
    )
    assert (
        owner.get("/api/payments/preview/?customer=999999&amount=1", HTTP_HOST=A).status_code == 404
    )


def test_invoice_with_payment_lines_and_statuses_in_the_list(setup) -> None:  # type: ignore[no-untyped-def]
    cust, item, cash = setup
    admin = signed_in(A, "adm")
    body = inv(cust, item, 3, payments=[{"financial_account_id": cash, "amount": "100.00"}])
    r = call(admin, "post", "/api/sales/invoices/", A, body, key="w")
    assert r.status_code == 201 and r.json()["payments"][0]["amount"] == "100.00"
    assert r.json()["paid_status"] is None  # nothing approved yet
    bad = call(
        admin,
        "post",
        "/api/sales/invoices/",
        A,
        inv(cust, item, 1, payments=[{"financial_account_id": 99999, "amount": "1"}]),
        key="w2",
    )
    assert bad.status_code == 400
    assert admin.get("/api/sales/invoices/", HTTP_HOST=A).json()["count"] == 1  # nothing half-saved
    owner = signed_in(A, "owner")
    iid, pid = r.json()["id"], r.json()["payments"][0]["id"]
    call(owner, "post", f"/api/approvals/INV/{iid}/approve/", A)
    call(owner, "post", f"/api/approvals/PAY/{pid}/approve/", A)
    detail = owner.get(f"/api/sales/invoices/{iid}/", HTTP_HOST=A).json()
    assert (detail["paid"], detail["due"], detail["paid_status"]) == (
        "100.00",
        "200.00",
        "partly_paid",
    )
    flt = owner.get("/api/sales/invoices/?paid_status=partly_paid", HTTP_HOST=A).json()
    assert [x["id"] for x in flt["rows"]] == [iid] and flt["still_owed"] == "200.00"
    assert owner.get("/api/sales/invoices/?paid_status=paid", HTTP_HOST=A).json()["rows"] == []


def test_edit_invoice_payment_lines_through_the_api(setup) -> None:  # type: ignore[no-untyped-def]
    cust, item, cash = setup
    admin = signed_in(A, "adm")
    r = call(
        admin,
        "post",
        "/api/sales/invoices/",
        A,
        inv(cust, item, 3, payments=[{"financial_account_id": cash, "amount": "100.00"}]),
        key="e",
    ).json()
    pid = r["payments"][0]["id"]
    out = call(
        admin,
        "patch",
        f"/api/sales/invoices/{r['id']}/",
        A,
        {
            "payments": [
                {"id": pid, "amount": "30.00"},
                {"financial_account_id": cash, "amount": "5.00"},
            ]
        },
    )
    assert out.status_code == 200 and sorted(p["amount"] for p in out.json()["payments"]) == [
        "30.00",
        "5.00",
    ]
    out = call(admin, "patch", f"/api/sales/invoices/{r['id']}/", A, {"payments": []})
    assert {p["status"] for p in out.json()["payments"]} == {"cancelled"}
    assert (
        call(admin, "patch", f"/api/sales/invoices/{r['id']}/", A, {"memo": "ok"}).status_code
        == 200
    )


def test_other_farms_payments_are_404(setup) -> None:  # type: ignore[no-untyped-def]
    cust, _, cash = setup
    body = {
        "customer_id": cust,
        "financial_account_id": cash,
        "amount": "10.00",
        "doc_date": "2026-11-06",
    }
    pid = call(signed_in(A, "adm"), "post", "/api/payments/", A, body, key="z").json()["id"]
    b = signed_in(B, "boss-b")
    assert b.get(f"/api/payments/{pid}/", HTTP_HOST=B).status_code == 404
    assert call(b, "patch", f"/api/payments/{pid}/", B, {"amount": "1.00"}).status_code == 404
    assert b.get("/api/payments/", HTTP_HOST=B).json()["rows"] == []
    assert b.get(f"/api/payments/preview/?customer={cust}&amount=5", HTTP_HOST=B).status_code == 404
    assert (
        call(b, "post", "/api/payments/", B, body, key="z2").status_code == 400
    )  # unknown customer there
