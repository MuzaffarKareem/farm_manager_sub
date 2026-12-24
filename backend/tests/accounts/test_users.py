"""M7b: people and roles. The Owner changes them, Admin only lists them, the service checks the
Owner again whatever the screen allowed, and nothing crosses to another farm (SRS 17, 22.4)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from django.test import Client

from apps.accounts import services
from apps.accounts.models import Membership, PersonFarm, Role
from apps.approvals.services import NotOwner
from apps.audit.models import AuditEvent
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.partners.models import Partner
from tests.accounts.helpers import PASSWORD, A, B, custom_member, sign_in
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
STRONG = "a-very-long-secret-7"


def post(c: Client, host: str, url: str, data: Any, method: str = "post") -> Any:
    return getattr(c, method)(
        url, json.dumps(data), content_type="application/json", HTTP_HOST=host
    )


@pytest.fixture
def farm(farm_a: Farm) -> Farm:
    make_member(farm_a, "owner", role="owner")
    make_member(farm_a, "admin", role="admin")
    return farm_a


@pytest.fixture
def owner(farm: Farm) -> Client:
    return sign_in(A, "owner")


def membership_id(farm: Farm, username: str) -> int:
    with farm_context(farm):
        return Membership.objects.get(farm_username=username).pk


def add(owner: Client, username: str = "sara", role: str = "admin", **extra: Any) -> Any:
    return post(
        owner,
        A,
        "/api/users/",
        {"farm_username": username, "password": STRONG, "role": role, **extra},
    )


# --- adding people ------------------------------------------------------------------------------


def test_owner_adds_a_person_who_can_sign_in(farm: Farm, owner: Client) -> None:
    r = add(owner, "Sara ", display_name="Sara K")
    assert r.status_code == 201, r.content
    assert r.json()["farm_username"] == "sara" and r.json()["role"] == "admin"
    me = sign_in(A, "sara", STRONG).get("/api/auth/me/", HTTP_HOST=A).json()
    assert me["role"] == "admin" and me["farm_username"] == "sara"
    with farm_context(farm):
        event = AuditEvent.objects.get(action="user.add")
        assert event.after["farm_username"] == "sara"
        assert "password" not in json.dumps(event.after)


@pytest.mark.parametrize("password", ["short1", "1234567890123", "password1234", ""])
def test_weak_passwords_are_refused(owner: Client, password: str) -> None:
    r = post(
        owner, A, "/api/users/", {"farm_username": "x-user", "password": password, "role": "admin"}
    )
    assert r.status_code == 400


@pytest.mark.parametrize("username", ["ab", "has space", "-lead", "UPPER!", ""])
def test_bad_usernames_are_refused(owner: Client, username: str) -> None:
    assert add(owner, username).status_code == 400


def test_username_is_unique_per_farm_only(farm: Farm, farm_b: Farm, owner: Client) -> None:
    assert add(owner, "sara").status_code == 201
    assert add(owner, "SARA").status_code == 400
    make_member(farm_b, "boss", role="owner")
    other = sign_in(B, "boss")
    r = post(
        other,
        B,
        "/api/users/",
        {"farm_username": "sara", "password": STRONG, "role": "admin"},
    )
    assert r.status_code == 201


def test_role_owner_cannot_be_chosen(owner: Client) -> None:
    r = add(owner, "second", role="owner")
    assert r.status_code == 400 and "Transfer ownership" in r.json()["detail"]


def test_custom_role_needs_an_active_role_of_this_farm(farm: Farm, owner: Client) -> None:
    assert add(owner, "clerk1", role="custom").status_code == 400
    role = post(owner, A, "/api/roles/", {"name": "Clerk", "codes": ["sales.create"]}).json()
    ok = add(owner, "clerk1", role="custom", custom_role_id=role["id"])
    assert ok.status_code == 201, ok.content
    assert ok.json()["role_name"] == "Clerk"
    c1 = sign_in(A, "clerk1", STRONG).get("/api/auth/me/", HTTP_HOST=A).json()
    assert c1["permissions"] == ["sales.create"]


# --- who may do it ------------------------------------------------------------------------------


def test_admin_lists_people_but_changes_nothing(farm: Farm) -> None:
    admin = sign_in(A, "admin")
    listing = admin.get("/api/users/", HTTP_HOST=A)
    assert listing.status_code == 200
    assert {u["farm_username"] for u in listing.json()} == {"owner", "admin"}
    target = membership_id(farm, "owner")
    calls = [
        ("post", "/api/users/", {"farm_username": "zed1", "password": STRONG, "role": "admin"}),
        ("patch", f"/api/users/{target}/", {"role": "admin"}),
        ("post", f"/api/users/{target}/deactivate/", {}),
        ("post", f"/api/users/{target}/reset-password/", {"password": STRONG}),
        ("put", f"/api/users/{target}/partner/", {"partner_id": None}),
        ("post", "/api/users/ownership/", {"membership_id": target, "password": PASSWORD}),
        ("post", "/api/roles/", {"name": "x", "codes": []}),
    ]
    for method, url, data in calls:
        assert post(admin, A, url, data, method).status_code == 403, url


def test_services_check_the_owner_again(farm: Farm) -> None:
    with farm_context(farm):
        admin = Membership.objects.get(farm_username="admin").person
        owner_m = Membership.objects.get(farm_username="owner")
        cases = [
            lambda: services.add_user(
                actor=admin, farm_username="zed1", password=STRONG, role="admin"
            ),
            lambda: services.change_role(actor=admin, membership_id=owner_m.pk, role="admin"),
            lambda: services.set_active(actor=admin, membership_id=owner_m.pk, active=False),
            lambda: services.reset_password(actor=admin, membership_id=owner_m.pk, password=STRONG),
            lambda: services.link_partner(actor=admin, membership_id=owner_m.pk, partner_id=None),
            lambda: services.transfer_ownership(
                actor=admin, membership_id=owner_m.pk, password=PASSWORD
            ),
            lambda: services.create_role(actor=admin, name="x1", codes=[]),
            lambda: services.update_role(actor=admin, role_id=1, name="x1"),
        ]
        for call in cases:
            with pytest.raises(NotOwner):
                call()


# --- role changes, deactivation -----------------------------------------------------------------


def test_role_change_is_audited_and_never_touches_the_owner(farm: Farm, owner: Client) -> None:
    admin_id = membership_id(farm, "admin")
    role = post(owner, A, "/api/roles/", {"name": "Clerk", "codes": ["sales.view"]}).json()
    r = post(
        owner,
        A,
        f"/api/users/{admin_id}/",
        {"role": "custom", "custom_role_id": role["id"]},
        "patch",
    )
    assert r.status_code == 200 and r.json()["role"] == "custom"
    with farm_context(farm):
        e = AuditEvent.objects.get(action="user.role_change")
        assert e.before["role"] == "admin" and e.after["custom_role"] == "Clerk"
    back = post(owner, A, f"/api/users/{admin_id}/", {"role": "admin"}, "patch")
    assert back.status_code == 200 and back.json()["custom_role_id"] is None
    owner_id = membership_id(farm, "owner")
    assert post(owner, A, f"/api/users/{owner_id}/", {"role": "admin"}, "patch").status_code == 400


def test_deactivate_ends_sessions_and_blocks_sign_in(farm: Farm, owner: Client) -> None:
    admin = sign_in(A, "admin")
    assert admin.get("/api/sales/invoices/", HTTP_HOST=A).status_code == 200
    admin_id = membership_id(farm, "admin")
    assert post(owner, A, f"/api/users/{admin_id}/deactivate/", {}).status_code == 200
    assert admin.get("/api/sales/invoices/", HTTP_HOST=A).status_code in (401, 403)
    assert admin.get("/api/auth/me/", HTTP_HOST=A).status_code in (401, 403)
    bad = Client().post(
        "/api/auth/login/",
        json.dumps({"username": "admin", "password": PASSWORD}),
        content_type="application/json",
        HTTP_HOST=A,
    )
    assert bad.status_code == 400
    with farm_context(farm):  # nothing is deleted
        assert Membership.objects.filter(farm_username="admin", is_active=False).exists()
        assert AuditEvent.objects.filter(action="user.deactivate").exists()
    assert post(owner, A, f"/api/users/{admin_id}/activate/", {}).status_code == 200
    assert sign_in(A, "admin").get("/api/auth/me/", HTTP_HOST=A).status_code == 200


def test_the_owner_cannot_be_deactivated(farm: Farm, owner: Client) -> None:
    owner_id = membership_id(farm, "owner")
    r = post(owner, A, f"/api/users/{owner_id}/deactivate/", {})
    assert r.status_code == 400 and "transfer ownership" in r.json()["detail"]


def test_person_farm_follows_active_memberships(farm: Farm, owner: Client) -> None:
    admin_id = membership_id(farm, "admin")
    with farm_context(farm):
        person_id = Membership.objects.get(pk=admin_id).person_id
    assert PersonFarm.objects.filter(person_id=person_id, farm=farm).exists()
    post(owner, A, f"/api/users/{admin_id}/deactivate/", {})
    assert not PersonFarm.objects.filter(person_id=person_id).exists()
    post(owner, A, f"/api/users/{admin_id}/activate/", {})
    assert PersonFarm.objects.filter(person_id=person_id, farm=farm).exists()


# --- password reset (FR-U-6) --------------------------------------------------------------------


def test_owner_resets_a_single_farm_persons_password(farm: Farm, owner: Client) -> None:
    admin = sign_in(A, "admin")
    admin_id = membership_id(farm, "admin")
    r = post(owner, A, f"/api/users/{admin_id}/reset-password/", {"password": STRONG})
    assert r.status_code == 200
    assert admin.get("/api/auth/me/", HTTP_HOST=A).status_code in (401, 403)  # signed out
    assert sign_in(A, "admin", STRONG).get("/api/auth/me/", HTTP_HOST=A).status_code == 200
    with farm_context(farm):
        assert "password" not in json.dumps(
            AuditEvent.objects.get(action="user.reset_password").after
        )
    weak = post(owner, A, f"/api/users/{admin_id}/reset-password/", {"password": "short"})
    assert weak.status_code == 400


def test_owner_cannot_reset_a_multi_farm_persons_password(
    farm: Farm, farm_b: Farm, owner: Client
) -> None:
    with farm_context(farm):
        person = Membership.objects.get(farm_username="admin").person
    with farm_context(farm_b):
        Membership.objects.create(person=person, role="admin", farm_username="admin-b")
    admin_id = membership_id(farm, "admin")
    r = post(owner, A, f"/api/users/{admin_id}/reset-password/", {"password": STRONG})
    assert r.status_code == 400
    assert r.json()["detail"] == (
        "This person uses more than one farm and resets their own password."
    )
    person.refresh_from_db()
    assert person.check_password(PASSWORD)  # unchanged


def test_owner_cannot_reset_their_own_password_here(farm: Farm, owner: Client) -> None:
    owner_id = membership_id(farm, "owner")
    assert (
        post(owner, A, f"/api/users/{owner_id}/reset-password/", {"password": STRONG}).status_code
        == 400
    )


# --- ownership ----------------------------------------------------------------------------------


def test_ownership_moves_only_with_the_owners_password(farm: Farm, owner: Client) -> None:
    admin_id = membership_id(farm, "admin")
    no = post(owner, A, "/api/users/ownership/", {"membership_id": admin_id, "password": "nope"})
    assert no.status_code == 400
    ok = post(owner, A, "/api/users/ownership/", {"membership_id": admin_id, "password": PASSWORD})
    assert ok.status_code == 200
    with farm_context(farm):
        roles = dict(Membership.objects.values_list("farm_username", "role"))
        assert roles == {"owner": "admin", "admin": "owner"}
        assert Membership.objects.filter(role="owner").count() == 1
        assert AuditEvent.objects.filter(action="user.transfer_ownership").exists()
    old = sign_in(A, "owner")
    assert (
        post(
            old, A, "/api/users/ownership/", {"membership_id": admin_id, "password": PASSWORD}
        ).status_code
        == 403
    )
    new = sign_in(A, "admin")
    assert "approvals.decide" in new.get("/api/auth/me/", HTTP_HOST=A).json()["permissions"]


def test_ownership_needs_an_active_other_member(farm: Farm, owner: Client) -> None:
    owner_id = membership_id(farm, "owner")
    admin_id = membership_id(farm, "admin")
    me = post(owner, A, "/api/users/ownership/", {"membership_id": owner_id, "password": PASSWORD})
    assert me.status_code == 400
    post(owner, A, f"/api/users/{admin_id}/deactivate/", {})
    off = post(owner, A, "/api/users/ownership/", {"membership_id": admin_id, "password": PASSWORD})
    assert off.status_code == 400


# --- partner link -------------------------------------------------------------------------------


def test_partner_link_is_data_not_a_role(farm: Farm, owner: Client) -> None:
    with farm_context(farm):
        p1 = Partner.objects.create(name="Ali")
        p2 = Partner.objects.create(name="Bilal")
    admin_id = membership_id(farm, "admin")
    r = post(owner, A, f"/api/users/{admin_id}/partner/", {"partner_id": p1.pk}, "put")
    assert r.status_code == 200 and r.json()["partner"] == "Ali" and r.json()["role"] == "admin"
    again = post(owner, A, f"/api/users/{admin_id}/partner/", {"partner_id": p2.pk}, "put")
    assert again.status_code == 400  # a login has at most one partner
    third = make_member(farm, "sara", role="admin")
    with farm_context(farm):
        sara_id = Membership.objects.get(person=third).pk
    taken = post(owner, A, f"/api/users/{sara_id}/partner/", {"partner_id": p1.pk}, "put")
    assert taken.status_code == 400  # a partner has at most one login
    cleared = post(owner, A, f"/api/users/{admin_id}/partner/", {"partner_id": None}, "put")
    assert cleared.json()["partner_id"] is None
    assert (
        post(owner, A, f"/api/users/{sara_id}/partner/", {"partner_id": p1.pk}, "put").status_code
        == 200
    )


# --- roles --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "code",
    [
        "approvals.decide",
        "partners.allocate_profit",
        "reports.carry_over_edit",
        "users.manage",
        "subscription.manage",
        "settings.branding",
    ],
)
def test_a_role_can_never_get_an_owner_only_code(farm: Farm, owner: Client, code: str) -> None:
    r = post(owner, A, "/api/roles/", {"name": "Boss", "codes": ["sales.view", code]})
    assert r.status_code == 400 and code in r.json()["detail"]
    ok = post(owner, A, "/api/roles/", {"name": "Fine", "codes": ["sales.view"]}).json()
    again = post(owner, A, f"/api/roles/{ok['id']}/", {"codes": [code]}, "put")
    assert again.status_code == 400
    with farm_context(farm):
        assert not Role.objects.get(pk=ok["id"]).permissions.filter(code=code).exists()


def test_role_edit_changes_codes_and_is_audited(farm: Farm, owner: Client) -> None:
    role = post(owner, A, "/api/roles/", {"name": "Data entry", "codes": ["sales.create"]}).json()
    assert role["codes"] == ["sales.create"]
    r = post(
        owner, A, f"/api/roles/{role['id']}/", {"codes": ["payments.create", "sales.create"]}, "put"
    )
    assert r.json()["codes"] == ["payments.create", "sales.create"]
    r = post(owner, A, f"/api/roles/{role['id']}/", {"codes": ["payments.create"]}, "put")
    assert r.json()["codes"] == ["payments.create"]
    unknown = post(owner, A, f"/api/roles/{role['id']}/", {"codes": ["nope.view"]}, "put")
    assert unknown.status_code == 400
    dup = post(owner, A, "/api/roles/", {"name": "data ENTRY", "codes": []})
    assert dup.status_code == 400
    with farm_context(farm):
        assert AuditEvent.objects.filter(action="role.update").count() == 2


def test_a_role_in_use_cannot_be_switched_off(farm: Farm, owner: Client) -> None:
    role = post(owner, A, "/api/roles/", {"name": "Clerk", "codes": []}).json()
    add(owner, "clerk1", role="custom", custom_role_id=role["id"])
    r = post(owner, A, f"/api/roles/{role['id']}/", {"is_active": False}, "put")
    assert r.status_code == 400
    assert owner.get("/api/roles/", HTTP_HOST=A).json()[0]["people"] == 1


def test_code_catalog_hides_the_owner_only_codes(owner: Client) -> None:
    data = owner.get("/api/roles/codes/", HTTP_HOST=A).json()
    shown = {m["view"] for m in data["modules"]} | {
        m["create"] for m in data["modules"] if m["create"]
    }
    shown |= {o["code"] for o in data["other"]}
    assert not shown & set(data["owner_only"]) and "sales.create" in shown


# --- isolation ----------------------------------------------------------------------------------


def test_another_farms_people_and_roles_are_invisible(
    farm: Farm, farm_b: Farm, owner: Client
) -> None:
    make_member(farm_b, "boss", role="owner")
    custom_member(farm_b, "clerk-b", ["sales.view"])
    b = sign_in(B, "boss")
    assert {u["farm_username"] for u in b.get("/api/users/", HTTP_HOST=B).json()} == {
        "boss",
        "clerk-b",
    }
    assert {u["farm_username"] for u in owner.get("/api/users/", HTTP_HOST=A).json()} == {
        "owner",
        "admin",
    }
    assert [r["name"] for r in owner.get("/api/roles/", HTTP_HOST=A).json()] == []
    a_admin = membership_id(farm, "admin")
    assert post(b, B, f"/api/users/{a_admin}/", {"role": "admin"}, "patch").status_code == 400
    assert post(b, B, f"/api/users/{a_admin}/deactivate/", {}).status_code == 400
