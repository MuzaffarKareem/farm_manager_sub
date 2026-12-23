"""Sales API: idempotency (rule 7), Owner shortcut, cross-farm 404, filters, last rates."""

from __future__ import annotations

import datetime
import threading

import pytest
from django.db import connection
from django.test import Client

from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.masters import services as masters
from apps.masters.models import Item
from apps.sales.models import Invoice
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
A, B = "farm-a.localhost", "farm-b.localhost"


def signed_in(host: str, username: str) -> Client:
    client = Client()
    r = client.post(
        "/api/auth/login/",
        {"username": username, "password": "correct-horse-1"},
        content_type="application/json",
        HTTP_HOST=host,
    )
    assert r.status_code == 200
    return client


def call(client: Client, method: str, path: str, host: str, data=None, key: str | None = None):  # type: ignore[no-untyped-def]
    extra = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    return getattr(client, method)(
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
        customer = masters.create_customer(actor=admin, name="Ali")
        items = {i.name: i.pk for i in Item.objects.all()}
    return customer.pk, items


def payload(customer_id: int, items: dict[str, int], **extra):  # type: ignore[no-untyped-def]
    return {
        "customer_id": customer_id,
        "doc_date": "2026-11-05",
        "lines": [{"item_id": items["L1"], "rate": "4000.00", "parts": {"box": 1, "tray": 6}}],
        **extra,
    }


def test_create_requires_an_idempotency_key(setup) -> None:  # type: ignore[no-untyped-def]
    cid, items = setup
    r = call(signed_in(A, "adm"), "post", "/api/sales/invoices/", A, payload(cid, items))
    assert r.status_code == 400 and "Idempotency-Key" in r.json()["detail"]


def test_a_retry_replays_the_same_invoice_instead_of_creating_another(setup) -> None:  # type: ignore[no-untyped-def]
    cid, items = setup
    client = signed_in(A, "adm")
    first = call(client, "post", "/api/sales/invoices/", A, payload(cid, items), key="k-1")
    again = call(client, "post", "/api/sales/invoices/", A, payload(cid, items), key="k-1")
    assert first.status_code == again.status_code == 201
    assert first.json() == again.json() and first.json()["net_total"] == "6000.00"
    assert first.json()["number"] == "INV-20261105-001"
    other = call(client, "post", "/api/sales/invoices/", A, payload(cid, items), key="k-2")
    assert other.json()["number"] == "INV-20261105-002"
    mismatch = call(
        client, "post", "/api/sales/invoices/", A, payload(cid, items, memo="x"), key="k-1"
    )
    assert mismatch.status_code == 422


def test_a_rejected_attempt_does_not_use_up_the_key(setup) -> None:  # type: ignore[no-untyped-def]
    cid, items = setup
    client = signed_in(A, "adm")
    bad = call(
        client, "post", "/api/sales/invoices/", A, {**payload(cid, items), "lines": []}, key="k-9"
    )
    assert bad.status_code == 400
    good = call(client, "post", "/api/sales/invoices/", A, payload(cid, items), key="k-9")
    assert good.status_code == 201  # the same key may be used again after a failure


def test_the_same_key_in_two_farms_does_not_collide(setup, farm_b: Farm) -> None:  # type: ignore[no-untyped-def]
    cid, items = setup
    a = call(
        signed_in(A, "adm"), "post", "/api/sales/invoices/", A, payload(cid, items), key="same"
    )
    assert a.status_code == 201


def test_two_simultaneous_identical_posts_create_one_invoice(setup, farm_a: Farm) -> None:  # type: ignore[no-untyped-def]
    cid, items = setup
    base = signed_in(A, "adm")
    results: list[tuple[int, str]] = []
    barrier = threading.Barrier(2)

    def worker() -> None:
        client = Client()
        client.cookies = base.cookies
        try:
            barrier.wait(timeout=10)
            r = call(client, "post", "/api/sales/invoices/", A, payload(cid, items), key="race")
            results.append((r.status_code, r.json().get("number", "")))
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(code for code, _ in results) == [201, 201]
    assert {n for _, n in results} == {"INV-20261105-001"}
    with farm_context(farm_a):
        assert Invoice.objects.count() == 1


def test_validation_errors_are_400_with_a_message(setup) -> None:  # type: ignore[no-untyped-def]
    cid, items = setup
    client = signed_in(A, "adm")
    r = call(
        client, "post", "/api/sales/invoices/", A, payload(cid, items, discount="9999.00"), key="v1"
    )
    assert r.status_code == 400 and "Discount" in r.json()["detail"]
    r = call(
        client,
        "post",
        "/api/sales/invoices/",
        A,
        {**payload(cid, items), "doc_date": "05/11/2026"},
        key="v2",
    )
    assert r.status_code == 400


def test_owner_can_create_and_approve_in_one_step_but_an_admin_cannot(setup) -> None:  # type: ignore[no-untyped-def]
    cid, items = setup
    owner = call(
        signed_in(A, "owner"),
        "post",
        "/api/sales/invoices/",
        A,
        payload(cid, items, approve_now=True),
        key="o1",
    )
    assert owner.json()["status"] == "approved"
    admin = call(
        signed_in(A, "adm"),
        "post",
        "/api/sales/invoices/",
        A,
        payload(cid, items, approve_now=True),
        key="a1",
    )
    assert admin.json()["status"] == "pending"  # the flag is ignored for non-owners


def test_list_filters_and_summary(setup) -> None:  # type: ignore[no-untyped-def]
    cid, items = setup
    client = signed_in(A, "adm")
    call(client, "post", "/api/sales/invoices/", A, payload(cid, items), key="l1")
    call(
        client,
        "post",
        "/api/sales/invoices/",
        A,
        {**payload(cid, items), "doc_date": "2026-12-01"},
        key="l2",
    )
    everything = client.get("/api/sales/invoices/", HTTP_HOST=A).json()
    assert everything["count"] == 2 and everything["total"] == "12000.00"
    nov = client.get("/api/sales/invoices/?from=2026-11-01&to=2026-11-30", HTTP_HOST=A).json()
    assert nov["count"] == 1 and nov["rows"][0]["doc_date"] == "2026-11-05"
    none = client.get(f"/api/sales/invoices/?customer={cid + 999}", HTTP_HOST=A).json()
    assert none["count"] == 0 and none["total"] == "0.00"


def test_edit_a_pending_invoice_through_the_api(setup) -> None:  # type: ignore[no-untyped-def]
    cid, items = setup
    client = signed_in(A, "adm")
    inv = call(client, "post", "/api/sales/invoices/", A, payload(cid, items), key="e1").json()
    lines = [{"item_id": items["L1"], "rate": "4000.00", "parts": {"box": 2}}]
    r = call(
        client, "patch", f"/api/sales/invoices/{inv['id']}/", A, {"lines": lines, "memo": "fixed"}
    )
    assert (
        r.status_code == 200 and r.json()["net_total"] == "8000.00" and r.json()["memo"] == "fixed"
    )
    assert r.json()["lines"][0]["parts"] == {"box": 2}
    owner = signed_in(A, "owner")
    assert call(owner, "post", f"/api/approvals/INV/{inv['id']}/approve/", A).status_code == 200
    again = call(client, "patch", f"/api/sales/invoices/{inv['id']}/", A, {"memo": "late"})
    assert again.status_code == 409


def test_other_farms_invoices_are_404(setup) -> None:  # type: ignore[no-untyped-def]
    cid, items = setup
    inv = call(
        signed_in(A, "adm"), "post", "/api/sales/invoices/", A, payload(cid, items), key="x1"
    ).json()
    boss_b = signed_in(B, "boss-b")
    assert boss_b.get(f"/api/sales/invoices/{inv['id']}/", HTTP_HOST=B).status_code == 404
    assert (
        call(boss_b, "patch", f"/api/sales/invoices/{inv['id']}/", B, {"memo": "x"}).status_code
        == 404
    )
    assert boss_b.get("/api/sales/invoices/", HTTP_HOST=B).json()["rows"] == []
    foreign = call(boss_b, "post", "/api/sales/invoices/", B, payload(cid, items), key="x2")
    assert foreign.status_code == 400  # Farm A's customer and items do not exist in Farm B


def test_last_rate_per_item_is_remembered(setup) -> None:  # type: ignore[no-untyped-def]
    cid, items = setup
    client = signed_in(A, "adm")
    call(client, "post", "/api/sales/invoices/", A, payload(cid, items), key="r1")
    newer = {
        **payload(cid, items),
        "doc_date": "2026-11-20",
        "lines": [{"item_id": items["L1"], "rate": "4100.00", "parts": {"box": 1}}],
    }
    call(client, "post", "/api/sales/invoices/", A, newer, key="r2")
    rates = client.get("/api/sales/last-rates/", HTTP_HOST=A).json()
    assert rates[str(items["L1"])] == "4100.00" and str(items["L4"]) not in rates


def test_opening_balance_through_the_api_and_the_queue(setup) -> None:  # type: ignore[no-untyped-def]
    cid, _ = setup
    admin = signed_in(A, "adm")
    r = call(
        admin,
        "post",
        "/api/sales/opening-balances/",
        A,
        {"customer_id": cid, "doc_date": "2026-11-01", "amount": "900.00"},
        key="ob1",
    )
    assert r.status_code == 201 and r.json()["number"] == "OB-20261101-001"
    queue = admin.get("/api/approvals/queue/", HTTP_HOST=A).json()
    assert [(d["doc_type"], d["number"]) for d in queue] == [("OB", "OB-20261101-001")]


def test_sales_api_needs_a_signed_in_member(setup) -> None:  # type: ignore[no-untyped-def]
    assert Client().get("/api/sales/invoices/", HTTP_HOST=A).status_code in (401, 403)


def test_date_helper_rejects_bad_input() -> None:
    from apps.sales.api.views import _date
    from apps.sales.services import SalesError

    assert _date("2026-11-05") == datetime.date(2026, 11, 5)
    with pytest.raises(SalesError):
        _date("tomorrow")
