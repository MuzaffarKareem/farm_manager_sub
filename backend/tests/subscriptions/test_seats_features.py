"""M8c: people limits (FR-B1, 18.4) and plan features (FR-U-13, FR-V10)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.features import features_of, has_feature
from apps.accounts.models import Membership
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.subscriptions import services as s
from apps.subscriptions.models import FarmUsage, Plan, PlanFeature, Subscription
from tests.accounts.helpers import A, B, sign_in
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]


def post(c: Client, url: str, data: Any = None, host: str = A) -> Any:
    return c.post(url, json.dumps(data or {}), content_type="application/json", HTTP_HOST=host)


_KEYS = iter(range(10_000))


def patch(c: Client, url: str, data: Any, host: str = A) -> Any:
    return c.patch(url, json.dumps(data), content_type="application/json", HTTP_HOST=host)


def put(c: Client, url: str, data: Any, host: str = A) -> Any:
    return c.put(url, json.dumps(data), content_type="application/json", HTTP_HOST=host)


def keyed(c: Client, url: str, data: Any, host: str = A) -> Any:
    """A POST that creates a document needs an Idempotency-Key (rule 7)."""
    return c.post(
        url,
        json.dumps(data),
        content_type="application/json",
        HTTP_HOST=host,
        HTTP_IDEMPOTENCY_KEY=f"k{next(_KEYS)}",
    )


def new_user(c: Client, name: str, role: str = "admin", **extra: Any) -> Any:
    return post(
        c,
        "/api/users/",
        {"farm_username": name, "password": "a-very-long-secret-7", "role": role, **extra},
    )


def on_plan(farm: Farm, code: str) -> None:
    now = timezone.now()
    Subscription.objects.filter(farm=farm).update(plan=Plan.objects.get(code=code))
    s.record_payment(farm, plan_code=code, now=now) if code != "trial" else None


@pytest.fixture
def farm(farm_a: Farm) -> Farm:
    make_member(farm_a, "owner", role="owner")
    return farm_a


def people(farm: Farm) -> int:
    return FarmUsage.objects.get(farm=farm).people


# --- seats --------------------------------------------------------------------------------------


def test_trial_allows_two_people_the_owner_counted(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    assert people(farm) == 1
    assert new_user(owner, "second").status_code == 201
    r = new_user(owner, "third")
    assert r.status_code == 400 and "allows 2 people" in r.json()["detail"]
    assert people(farm) == 2


def test_waiting_invitations_hold_a_seat_and_use_turns_it_into_the_member(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    inv = post(owner, "/api/invitations/", {"role": "admin"})
    assert inv.status_code == 201
    assert new_user(owner, "blocked").status_code == 400  # owner + 1 waiting = 2 of 2
    assert post(owner, "/api/invitations/", {"role": "admin"}).status_code == 400
    joined = post(
        Client(),
        "/api/auth/join/",
        {"code": inv.json()["code"], "farm_username": "joiner", "password": "a-very-long-secret-7"},
    )
    assert joined.status_code in (200, 201), joined.content
    assert people(farm) == 2


def test_revoking_an_invitation_frees_its_seat(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    inv = post(owner, "/api/invitations/", {"role": "admin"}).json()
    assert new_user(owner, "blocked").status_code == 400
    assert post(owner, f"/api/invitations/{inv['id']}/revoke/").status_code == 200
    assert new_user(owner, "fits").status_code == 201


def test_deactivating_frees_a_seat_and_reactivating_needs_one(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    second = new_user(owner, "second").json()
    assert post(owner, f"/api/users/{second['id']}/deactivate/").status_code == 200
    assert people(farm) == 1
    third = new_user(owner, "third")
    assert third.status_code == 201
    back = post(owner, f"/api/users/{second['id']}/activate/")
    assert back.status_code == 400 and "allows 2 people" in back.json()["detail"]
    assert people(farm) == 2


def test_moving_to_a_smaller_plan_removes_nobody_it_only_stops_adding(farm: Farm) -> None:
    on_plan(farm, "standard")  # 6 people
    owner = sign_in(A, "owner")
    for n in range(3):
        assert new_user(owner, f"user{n}").status_code == 201
    Plan.objects.filter(code="standard").update(max_people=2)  # the operator lowers the limit
    assert people(farm) == 4
    assert owner.get("/api/users/", HTTP_HOST=A).status_code == 200
    assert new_user(owner, "more").status_code == 400
    with farm_context(farm):
        assert Membership.objects.filter(is_active=True).count() == 4  # nobody was removed


def test_the_counter_equals_the_active_memberships_after_every_kind_of_change(farm: Farm) -> None:
    on_plan(farm, "standard")
    owner = sign_in(A, "owner")
    ids = [new_user(owner, f"u{n}x").json()["id"] for n in range(3)]
    post(owner, f"/api/users/{ids[0]}/deactivate/")
    post(owner, f"/api/users/{ids[1]}/deactivate/")
    post(owner, f"/api/users/{ids[0]}/activate/")
    with farm_context(farm):
        assert people(farm) == Membership.objects.filter(is_active=True).count() == 3


def test_the_seat_limit_comes_from_the_plan_row_and_each_farm_has_its_own(
    farm: Farm, farm_b: Farm
) -> None:
    make_member(farm_b, "boss", role="owner")
    on_plan(farm_b, "business")  # 15
    owner, boss = sign_in(A, "owner"), sign_in(B, "boss")
    assert new_user(owner, "second").status_code == 201
    assert new_user(owner, "third").status_code == 400
    for n in range(5):
        assert (
            post(
                boss,
                "/api/users/",
                {"farm_username": f"b{n}x", "password": "a-very-long-secret-7", "role": "admin"},
                host=B,
            ).status_code
            == 201
        )


def test_a_farm_with_no_subscription_has_no_seats(farm: Farm) -> None:
    from apps.accounts.seats import seat_limit

    Subscription.objects.filter(farm=farm).delete()
    assert seat_limit(farm.pk) == 0


# --- features -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("plan", "purchases", "custom_roles", "own_domain", "export"),
    [
        ("trial", True, False, False, True),
        ("basic", False, False, False, True),
        ("standard", True, False, False, True),
        ("business", True, True, True, True),
    ],
)
def test_has_feature_follows_the_plan_rows(
    farm: Farm, plan: str, purchases: bool, custom_roles: bool, own_domain: bool, export: bool
) -> None:
    on_plan(farm, plan)
    assert has_feature(farm, "purchases") is purchases
    assert has_feature(farm, "custom_roles") is custom_roles
    assert has_feature(farm, "own_domain") is own_domain
    assert has_feature(farm, "export") is export
    assert has_feature(farm, "nonsense") is False
    assert features_of(farm)["two_step"] in ("optional", "required_owner")


def test_the_operator_can_turn_a_feature_on_and_off_without_code(farm: Farm) -> None:
    on_plan(farm, "basic")
    assert not has_feature(farm, "purchases")
    PlanFeature.objects.filter(plan__code="basic", key="purchases").update(value="on")
    assert has_feature(farm, "purchases")


def test_no_subscription_no_features(farm: Farm) -> None:
    Subscription.objects.filter(farm=farm).delete()
    assert not has_feature(farm, "export") and features_of(farm) == {}


def test_custom_roles_need_the_plan_but_existing_ones_keep_working(farm: Farm) -> None:
    on_plan(farm, "business")
    owner = sign_in(A, "owner")
    role = post(owner, "/api/roles/", {"name": "Clerk", "codes": ["masters.view"]})
    assert role.status_code == 201
    assert new_user(owner, "clerk1", "custom", custom_role_id=role.json()["id"]).status_code == 201
    # the farm moves to Standard: no custom roles, but the person keeps what the role gave
    Subscription.objects.filter(farm=farm).update(plan=Plan.objects.get(code="standard"))
    clerk = sign_in(A, "clerk1", "a-very-long-secret-7")
    assert clerk.get("/api/masters/customers/", HTTP_HOST=A).status_code == 200
    assert (
        post(owner, "/api/roles/", {"name": "Second", "codes": ["masters.view"]}).status_code == 400
    )
    again = new_user(owner, "clerk2", "custom", custom_role_id=role.json()["id"])
    assert again.status_code == 400 and "plan" in again.json()["detail"]
    assert (
        post(
            owner, "/api/invitations/", {"role": "custom", "custom_role_id": role.json()["id"]}
        ).status_code
        == 400
    )
    assert (
        put(
            owner,
            f"/api/roles/{role.json()['id']}/",
            {"name": "Renamed", "codes": ["masters.view"]},
        ).status_code
        == 400
    )
    assert new_user(owner, "admin2", "admin").status_code == 201


def test_purchases_off_blocks_new_and_changed_but_old_records_stay_readable(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    vendor = keyed(owner, "/api/purchases/vendors/", {"name": "Feed Co"})
    assert vendor.status_code == 201, vendor.content
    Subscription.objects.filter(farm=farm).update(plan=Plan.objects.get(code="basic"))
    # reading: vendors, statement, lists
    assert owner.get("/api/purchases/vendors/", HTTP_HOST=A).status_code == 200
    assert owner.get("/api/purchases/bills/", HTTP_HOST=A).status_code == 200
    assert (
        owner.get(
            f"/api/purchases/vendors/{vendor.json()['id']}/statement/", HTTP_HOST=A
        ).status_code
        == 200
    )
    # writing
    for url, data in [
        ("/api/purchases/vendors/", {"name": "Another"}),
        ("/api/purchases/items/", {"name": "Bags"}),
        ("/api/purchases/bills/", {}),
        ("/api/purchases/payments/", {}),
        ("/api/purchases/credit-notes/", {}),
        ("/api/purchases/opening-balances/", {}),
    ]:
        r = keyed(owner, url, data)
        assert r.status_code == 400 and "plan" in r.json()["detail"], url
    assert (
        patch(owner, f"/api/purchases/vendors/{vendor.json()['id']}/", {"name": "New"}).status_code
        == 400
    )
    # the rest of the farm is unaffected
    assert post(owner, "/api/masters/customers/", {"name": "Still fine"}).status_code == 201


def test_me_tells_the_screens_what_the_plan_includes(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    on_plan(farm, "basic")
    f = owner.get("/api/auth/me/", HTTP_HOST=A).json()["features"]
    assert f == {
        "purchases": False,
        "custom_roles": False,
        "own_domain": False,
        "export": True,
        "two_step": True,
    }
