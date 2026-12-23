"""Approval queue and ledger read API: Owner decides, Admin reads, other farms 404."""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.test import Client

from apps.approvals import services
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.ledger.starter import apply_starter_chart
from tests.conftest import make_member
from tests.probe_app.models import ProbeDocument

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
A, B = "farm-a.localhost", "farm-b.localhost"
DAY = datetime.date(2026, 11, 5)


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


@pytest.fixture
def setup(farm_a: Farm, farm_b: Farm):  # type: ignore[no-untyped-def]
    owner = make_member(farm_a, "owner", role="owner")
    admin = make_member(farm_a, "admin1", role="admin")
    make_member(farm_b, "boss-b", role="owner")
    for f in (farm_a, farm_b):
        with farm_context(f):
            apply_starter_chart()
    with farm_context(farm_a):
        doc = services.create_document(
            ProbeDocument, actor=admin, doc_date=DAY, amount=Decimal("40.00"), memo="m"
        )
    return owner, admin, doc


def post(client: Client, host: str, doc_type: str, pk: int, action: str, body: dict | None = None):  # type: ignore[no-untyped-def]
    return client.post(
        f"/api/approvals/{doc_type}/{pk}/{action}/",
        body or {},
        content_type="application/json",
        HTTP_HOST=host,
    )


def test_queue_lists_pending_documents_for_owner_and_admin(setup) -> None:  # type: ignore[no-untyped-def]
    _, _, doc = setup
    for user in ("owner", "admin1"):
        r = signed_in(A, user).get("/api/approvals/queue/", HTTP_HOST=A)
        assert r.status_code == 200
        assert [(d["doc_type"], d["number"], d["status"]) for d in r.json()] == [
            ("TST", doc.number, "pending")
        ]


def test_queue_requires_sign_in(setup) -> None:  # type: ignore[no-untyped-def]
    assert Client().get("/api/approvals/queue/", HTTP_HOST=A).status_code in (401, 403)


def test_admin_cannot_approve_through_the_api(setup) -> None:  # type: ignore[no-untyped-def]
    _, _, doc = setup
    assert post(signed_in(A, "admin1"), A, "TST", doc.pk, "approve").status_code == 403


def test_owner_approves_then_trial_balance_shows_it(setup) -> None:  # type: ignore[no-untyped-def]
    _, _, doc = setup
    owner = signed_in(A, "owner")
    assert post(owner, A, "TST", doc.pk, "approve").status_code == 200
    assert post(owner, A, "TST", doc.pk, "approve").status_code == 409  # not pending any more
    assert owner.get("/api/approvals/queue/", HTTP_HOST=A).json() == []
    tb = owner.get(f"/api/ledger/trial-balance/?as_of={DAY}", HTTP_HOST=A).json()
    rows = {r["code"]: r["balance"] for r in tb["rows"]}
    assert rows["5000"] == "40.00" and rows["4000"] == "-40.00"
    assert tb["total"] == "0.00"


def test_reject_needs_a_reason(setup) -> None:  # type: ignore[no-untyped-def]
    _, _, doc = setup
    owner = signed_in(A, "owner")
    assert post(owner, A, "TST", doc.pk, "reject", {"reason": ""}).status_code == 400
    assert post(owner, A, "TST", doc.pk, "reject", {"reason": "wrong"}).status_code == 200


def test_other_farms_documents_answer_404_for_every_action(setup) -> None:  # type: ignore[no-untyped-def]
    _, _, doc = setup
    boss_b = signed_in(B, "boss-b")
    for action in ("approve", "reject", "cancel", "reverse"):
        r = post(boss_b, B, "TST", doc.pk, action, {"reason": "x"})
        assert r.status_code == 404, action
    assert boss_b.get("/api/approvals/queue/", HTTP_HOST=B).json() == []
    assert post(boss_b, B, "NOPE", doc.pk, "approve").status_code == 404


def test_chart_of_accounts_is_listed_per_farm(setup) -> None:  # type: ignore[no-untyped-def]
    r = signed_in(A, "admin1").get("/api/ledger/accounts/", HTTP_HOST=A)
    assert r.status_code == 200 and "1010" in {a["code"] for a in r.json()}
