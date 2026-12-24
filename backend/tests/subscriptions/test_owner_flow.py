"""M8e: the banner (SRS 18.2), the Owner's Subscription page (FR-B7) and cancel / keep (FR-B4)."""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import Person
from apps.audit.models import AuditEvent
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.subscriptions import billing as b
from apps.subscriptions import services as s
from apps.subscriptions.models import Plan, Subscription
from tests.accounts.helpers import A, B, custom_member, sign_in
from tests.conftest import make_member
from tests.subscriptions.test_guards import set_state

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]


def post(c: Client, url: str, data: Any = None, host: str = A) -> Any:
    return c.post(url, json.dumps(data or {}), content_type="application/json", HTTP_HOST=host)


@pytest.fixture
def farm(farm_a: Farm) -> Farm:
    make_member(farm_a, "owner", role="owner")
    make_member(farm_a, "admin", role="admin")
    custom_member(farm_a, "clerk", ["masters.view"])
    Plan.objects.filter(code="trial").update(max_people=10)
    return farm_a


def me(c: Client, host: str = A) -> dict[str, Any]:
    return c.get("/api/auth/me/", HTTP_HOST=host).json()["subscription"]


# --- the banner, per state and role -------------------------------------------------------------


def test_banner_per_state_and_role(farm: Farm) -> None:
    clients = {r: sign_in(A, r) for r in ("owner", "admin", "clerk")}
    set_state(farm, s.TRIAL)
    for role, c in clients.items():
        got = me(c)
        assert got["state"] == "trial" and "Trial: 10 days left" in got["banner"], role
    set_state(farm, s.ACTIVE)
    assert all(me(c) == {"state": "active", "banner": None} for c in clients.values())
    set_state(farm, s.PAST_DUE)
    owner_line = me(clients["owner"])["banner"]
    assert "overdue" in owner_line and "pay by" in owner_line.lower()
    assert me(clients["admin"])["banner"] is None and me(clients["clerk"])["banner"] is None
    set_state(farm, s.SUSPENDED)
    admin_view = me(clients["admin"])
    assert admin_view["state"] == "suspended" and "read-only" in admin_view["banner"]
    assert "read-only" in me(clients["owner"])["banner"]
    set_state(farm, s.CANCELLED)
    assert "cancelled" in me(clients["owner"])["banner"]


def test_trial_banner_counts_days_and_says_one_day(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    Subscription.objects.filter(farm=farm).update(
        trial_ends_at=timezone.now() + dt.timedelta(hours=5)
    )
    assert me(owner)["banner"] == "Trial: 1 day left."


def test_a_pending_cancel_shows_to_the_owner_only(farm: Farm) -> None:
    owner, admin = sign_in(A, "owner"), sign_in(A, "admin")
    set_state(farm, s.ACTIVE)
    assert post(owner, "/api/subscription/cancel/", {"confirm": True}).status_code == 200
    assert "set to end on" in me(owner)["banner"] and me(admin)["banner"] is None


# --- the Owner's page ---------------------------------------------------------------------------


def test_only_the_owner_sees_the_page(farm: Farm) -> None:
    for who in ("admin", "clerk"):
        c = sign_in(A, who)
        assert c.get("/api/subscription/", HTTP_HOST=A).status_code == 403
        assert post(c, "/api/subscription/cancel/", {"confirm": True}).status_code == 403
        assert post(c, "/api/subscription/keep/").status_code == 403


def test_the_page_shows_plan_people_invoices_and_payments(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    op = Person.objects.create_operator("ops1", "correct-horse-1")
    set_state(farm, s.SUSPENDED)
    inv = b.create_invoice(
        farm, actor=op, plan_code="standard", amount="80.00", due_date=dt.date(2026, 2, 1)
    )
    b.record_payment(inv, actor=op, amount="30.00", paid_on=dt.date(2026, 1, 20))
    page = owner.get("/api/subscription/", HTTP_HOST=A).json()
    assert page["state"] == "suspended" and page["plan"] == "Trial"
    assert page["people"] == 3 and page["people_limit"] == 10 and page["waiting_invitations"] == 0
    assert page["features"]["purchases"] == "on"
    row = page["invoices"][0]
    assert (row["number"], row["amount"], row["outstanding"], row["plan"]) == (
        "SINV-000001",
        "80.00",
        "50.00",
        "Standard",
    )
    pay = page["payments"][0]
    assert (pay["invoice"], pay["amount"], pay["method"]) == (
        "SINV-000001",
        "30.00",
        "Bank transfer",
    )
    # paying the rest, in the operator's pages, moves the farm and the Owner sees it
    b.record_payment(inv, actor=op, amount="50.00", paid_on=dt.date(2026, 1, 21))
    page = owner.get("/api/subscription/", HTTP_HOST=A).json()
    assert (
        page["state"] == "active"
        and page["plan"] == "Standard"
        and page["invoices"][0]["outstanding"] == "0.00"
    )
    assert page["paid_until"]


def test_a_farm_sees_only_its_own_billing(farm: Farm, farm_b: Farm) -> None:
    make_member(farm_b, "boss", role="owner")
    op = Person.objects.create_operator("ops1", "correct-horse-1")
    b.create_invoice(farm, actor=op, plan_code="basic", amount="11.00")
    b.create_invoice(farm_b, actor=op, plan_code="basic", amount="22.00", memo="B only")
    a_page = sign_in(A, "owner").get("/api/subscription/", HTTP_HOST=A).json()
    b_page = sign_in(B, "boss").get("/api/subscription/", HTTP_HOST=B).json()
    assert [i["amount"] for i in a_page["invoices"]] == ["11.00"]
    assert [i["amount"] for i in b_page["invoices"]] == ["22.00"]
    assert b_page["people"] == 1 and a_page["people"] == 3


# --- cancel and keep ----------------------------------------------------------------------------


def test_cancel_needs_a_confirm(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    r = post(owner, "/api/subscription/cancel/", {})
    assert r.status_code == 400 and "Confirm" in r.json()["detail"]
    assert s.current_state(farm) == s.TRIAL


def test_cancel_in_trial_is_at_once_and_the_owner_can_still_sign_in_and_see_it(farm: Farm) -> None:
    owner, admin = sign_in(A, "owner"), sign_in(A, "admin")
    r = post(owner, "/api/subscription/cancel/", {"confirm": True})
    assert r.status_code == 200 and r.json()["state"] == "cancelled"
    assert admin.get("/api/masters/customers/", HTTP_HOST=A).status_code in (401, 403)  # Owner only
    assert owner.get("/api/subscription/", HTTP_HOST=A).json()["state"] == "cancelled"
    assert owner.get("/api/masters/customers/", HTTP_HOST=A).status_code == 200  # still readable
    with farm_context(farm):
        events = AuditEvent.objects.filter(action="subscription.cancel")
        assert events.count() == 1 and events.get().after == {"state": "cancelled"}
    assert post(owner, "/api/subscription/cancel/", {"confirm": True}).status_code == 400


def test_cancel_when_paid_waits_for_the_period_end_and_can_be_undone(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    set_state(farm, s.ACTIVE)
    r = post(owner, "/api/subscription/cancel/", {"confirm": True}).json()
    assert r["state"] == "active" and r["cancel_pending"] is True
    kept = post(owner, "/api/subscription/keep/").json()
    assert kept["cancel_pending"] is False
    assert post(owner, "/api/subscription/keep/").status_code == 400
    post(owner, "/api/subscription/cancel/", {"confirm": True})
    far = timezone.now() + dt.timedelta(days=45)
    assert s.evaluate(farm, now=far) == s.CANCELLED
    with farm_context(farm):
        actions = list(
            AuditEvent.objects.filter(action__startswith="subscription.")
            .order_by("id")
            .values_list("action", flat=True)
        )
    assert actions == ["subscription.cancel", "subscription.keep", "subscription.cancel"]


@pytest.mark.parametrize("state", [s.SUSPENDED, s.CANCELLED])
def test_the_owner_can_cancel_and_keep_even_when_the_farm_is_read_only(
    farm: Farm, state: str
) -> None:
    owner = sign_in(A, "owner")
    set_state(farm, state)
    assert owner.get("/api/subscription/", HTTP_HOST=A).status_code == 200
    r = post(owner, "/api/subscription/cancel/", {"confirm": True})
    assert r.status_code == (200 if state == s.SUSPENDED else 400)  # cancelled can't cancel again
    assert post(owner, "/api/subscription/keep/").status_code == 400  # nothing pending to keep


def test_a_cancelled_farm_comes_back_when_the_operator_records_a_payment(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    op = Person.objects.create_operator("ops1", "correct-horse-1")
    post(owner, "/api/subscription/cancel/", {"confirm": True})
    inv = b.create_invoice(farm, actor=op, plan_code="basic", amount="50.00")
    b.record_payment(inv, actor=op, amount="50.00", paid_on=dt.date(2026, 2, 1))
    assert owner.get("/api/subscription/", HTTP_HOST=A).json()["state"] == "active"
    assert post(owner, "/api/masters/customers/", {"name": "Back"}).status_code == 201
