"""M7c: invitations without e-mail, the join pages, the farm switcher and "change my password"
(FR-U-3, FR-U-7, FR-U-8; SRS 22.4)."""

from __future__ import annotations

import datetime
import json
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import Invitation, Membership, PersonFarm
from apps.accounts.services import INVALID_INVITATION
from apps.audit.models import AuditEvent
from apps.farms.context import farm_context
from apps.farms.models import Farm
from tests.accounts.helpers import PASSWORD, A, B, sign_in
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


def invite(owner: Client, host: str = A, role: str = "admin", **extra: Any) -> dict[str, Any]:
    r = post(owner, host, "/api/invitations/", {"role": role, **extra})
    assert r.status_code == 201, r.content
    return r.json()


def join(host: str, code: str, username: str = "newbie", password: str = STRONG) -> Any:
    return post(
        Client(),
        host,
        "/api/auth/join/",
        {"code": code, "farm_username": username, "password": password, "display_name": "New B"},
    )


# --- creating -----------------------------------------------------------------------------------


def test_the_code_is_shown_once_and_only_its_hash_is_kept(farm: Farm, owner: Client) -> None:
    made = invite(owner)
    assert len(made["code"].replace("-", "")) == 16 and made["state"] == "waiting"
    listing = owner.get("/api/invitations/", HTTP_HOST=A).json()
    assert len(listing) == 1 and "code" not in listing[0]
    with farm_context(farm):
        row = Invitation.objects.get()
        assert made["code"] not in row.code_hash and len(row.code_hash) == 64
        delta = row.expires_at - timezone.now()
        assert datetime.timedelta(days=6, hours=23) < delta <= datetime.timedelta(days=7)
        event = AuditEvent.objects.get(action="invitation.create")
        assert made["code"] not in json.dumps(event.after)


def test_only_the_owner_creates_or_revokes(farm: Farm, owner: Client) -> None:
    admin = sign_in(A, "admin")
    assert post(admin, A, "/api/invitations/", {"role": "admin"}).status_code == 403
    made = invite(owner)
    assert post(admin, A, f"/api/invitations/{made['id']}/revoke/", {}).status_code == 403
    assert admin.get("/api/invitations/", HTTP_HOST=A).status_code == 200  # may list
    assert post(owner, A, "/api/invitations/", {"role": "owner"}).status_code == 400


# --- joining as a new person --------------------------------------------------------------------


def test_new_person_joins_with_the_code_once(farm: Farm, owner: Client) -> None:
    made = invite(owner)
    r = join(A, made["code"].lower().replace("-", " "))  # forgiving about case and dashes
    assert r.status_code == 201, r.content
    me = sign_in(A, "newbie", STRONG).get("/api/auth/me/", HTTP_HOST=A).json()
    assert me["role"] == "admin"
    again = join(A, made["code"], username="another")
    assert again.status_code == 400 and again.json()["detail"] == INVALID_INVITATION
    state = owner.get("/api/invitations/", HTTP_HOST=A).json()[0]
    assert state["state"] == "used" and state["used_by"] == "New B"
    with farm_context(farm):
        assert AuditEvent.objects.filter(action="invitation.use").exists()


def test_every_bad_code_gets_the_same_answer(farm: Farm, owner: Client) -> None:
    waiting = invite(owner)
    expired = invite(owner)
    revoked = invite(owner)
    with farm_context(farm):
        Invitation.objects.filter(pk=expired["id"]).update(
            expires_at=timezone.now() - datetime.timedelta(seconds=1)
        )
    assert post(owner, A, f"/api/invitations/{revoked['id']}/revoke/", {}).status_code == 200
    assert post(owner, A, f"/api/invitations/{revoked['id']}/revoke/", {}).status_code == 400
    assert join(A, waiting["code"], "first1").status_code == 201
    states = {i["id"]: i["state"] for i in owner.get("/api/invitations/", HTTP_HOST=A).json()}
    assert states == {waiting["id"]: "used", expired["id"]: "expired", revoked["id"]: "revoked"}
    answers = {
        join(A, code, f"user{n}").json()["detail"]
        for n, code in enumerate(
            [waiting["code"], expired["code"], revoked["code"], "WRONG-WRONG-WRONG-WRON", ""]
        )
    }
    assert answers == {INVALID_INVITATION}


def test_a_code_of_one_farm_is_useless_in_another(farm: Farm, farm_b: Farm, owner: Client) -> None:
    make_member(farm_b, "boss", role="owner")
    made = invite(owner)
    r = join(B, made["code"])
    assert r.status_code == 400 and r.json()["detail"] == INVALID_INVITATION
    with farm_context(farm):
        assert Invitation.objects.get().used_at is None


def test_bad_username_or_password_leaves_the_code_unused(farm: Farm, owner: Client) -> None:
    made = invite(owner)
    assert join(A, made["code"], password="short").status_code == 400
    assert join(A, made["code"], username="x").status_code == 400
    assert join(A, made["code"], username="admin").status_code == 400  # taken
    assert join(A, made["code"], username="fine1").status_code == 201


def test_custom_role_invitation_gives_that_role(farm: Farm, owner: Client) -> None:
    role = post(owner, A, "/api/roles/", {"name": "Clerk", "codes": ["sales.create"]}).json()
    made = invite(owner, role="custom", custom_role_id=role["id"])
    assert made["role_name"] == "Clerk"
    assert join(A, made["code"], "clerk1").status_code == 201
    me = sign_in(A, "clerk1", STRONG).get("/api/auth/me/", HTTP_HOST=A).json()
    assert me["permissions"] == ["sales.create"]
    second = invite(owner, role="custom", custom_role_id=role["id"])
    with farm_context(farm):
        from apps.accounts.models import Role

        Role.objects.filter(pk=role["id"]).update(is_active=False)
    assert join(A, second["code"], "clerk2").status_code == 400


# --- a person who already has a login joins a second farm ---------------------------------------


def test_existing_person_joins_a_second_farm_and_switches(
    farm: Farm, farm_b: Farm, owner: Client
) -> None:
    make_member(farm_b, "boss", role="owner")
    boss_b = sign_in(B, "boss")
    code = invite(boss_b, B)["code"]
    admin = sign_in(A, "admin")
    r = post(
        admin,
        A,
        "/api/auth/accept-invitation/",
        {"address": "FARM-B.localhost:5173", "code": code, "farm_username": "admin-b"},
    )
    assert r.status_code == 201, r.content
    farms = admin.get("/api/auth/farms/", HTTP_HOST=A).json()
    assert [(f["name"], f["host"], f["current"]) for f in farms] == [
        ("Farm A", A, True),
        ("Farm B", B, False),
    ]
    in_b = sign_in(B, "admin-b")  # same password, B's own username
    assert in_b.get("/api/auth/me/", HTTP_HOST=B).json()["farm"] == "Farm B"
    assert [f["current"] for f in in_b.get("/api/auth/farms/", HTTP_HOST=B).json()][0] is True
    with farm_context(farm_b):
        assert AuditEvent.objects.filter(action="invitation.use").exists()
    with farm_context(farm):
        assert not AuditEvent.objects.filter(action="invitation.use").exists()
    # the single-farm rule now sees two farms
    reset = post(
        owner, A, f"/api/users/{_mid(farm, 'admin')}/reset-password/", {"password": STRONG}
    )
    assert reset.status_code == 400 and "more than one farm" in reset.json()["detail"]


def _mid(farm: Farm, name: str) -> int:
    with farm_context(farm):
        return Membership.objects.get(farm_username=name).pk


def test_switcher_has_one_row_for_a_one_farm_person(farm: Farm) -> None:
    rows = sign_in(A, "admin").get("/api/auth/farms/", HTTP_HOST=A).json()
    assert [r["name"] for r in rows] == ["Farm A"]


def test_joining_a_second_farm_fails_alike_for_every_wrong_input(
    farm: Farm, farm_b: Farm, owner: Client
) -> None:
    make_member(farm_b, "boss", role="owner")
    code = invite(sign_in(B, "boss"), B)["code"]
    admin = sign_in(A, "admin")
    own = {"address": A, "code": code, "farm_username": "x-user"}
    cases = [
        {**own, "address": "no-such-farm.localhost"},  # unknown address
        own,  # the farm they are already in
        {**own, "address": B, "code": "AAAA-BBBB-CCCC-DDDD"},  # wrong code
        {**own, "address": B, "code": ""},
    ]
    for data in cases:
        r = post(admin, A, "/api/auth/accept-invitation/", data)
        assert r.status_code == 400 and r.json()["detail"] == INVALID_INVITATION, data
    assert PersonFarm.objects.filter(farm=farm_b).count() == 1  # only the Owner; nobody joined


def test_a_taken_username_in_the_other_farm_keeps_the_code(farm: Farm, farm_b: Farm) -> None:
    make_member(farm_b, "boss", role="owner")
    boss_b = sign_in(B, "boss")
    code = invite(boss_b, B)["code"]
    admin = sign_in(A, "admin")
    clash = post(
        admin,
        A,
        "/api/auth/accept-invitation/",
        {"address": B, "code": code, "farm_username": "boss"},
    )
    assert clash.status_code == 400
    ok = post(
        admin,
        A,
        "/api/auth/accept-invitation/",
        {"address": B, "code": code, "farm_username": "admin-b"},
    )
    assert ok.status_code == 201
    second = post(
        admin,
        A,
        "/api/auth/accept-invitation/",
        {"address": B, "code": code, "farm_username": "admin-c"},
    )
    assert second.status_code == 400


# --- change my password -------------------------------------------------------------------------


def test_change_my_password(farm: Farm) -> None:
    mine = sign_in(A, "admin")
    other_session = sign_in(A, "admin")
    assert (
        post(
            mine,
            A,
            "/api/auth/change-password/",
            {"current_password": "nope", "new_password": STRONG},
        ).status_code
        == 400
    )
    for weak in ("short", "password1234", PASSWORD):
        r = post(
            mine,
            A,
            "/api/auth/change-password/",
            {"current_password": PASSWORD, "new_password": weak},
        )
        assert r.status_code == 400, weak
    ok = post(
        mine,
        A,
        "/api/auth/change-password/",
        {"current_password": PASSWORD, "new_password": STRONG},
    )
    assert ok.status_code == 200
    assert mine.get("/api/auth/me/", HTTP_HOST=A).status_code == 200  # this session stays
    assert other_session.get("/api/auth/me/", HTTP_HOST=A).status_code in (401, 403)
    old = Client().post(
        "/api/auth/login/",
        json.dumps({"username": "admin", "password": PASSWORD}),
        content_type="application/json",
        HTTP_HOST=A,
    )
    assert old.status_code == 400
    assert sign_in(A, "admin", STRONG).get("/api/auth/me/", HTTP_HOST=A).status_code == 200
    with farm_context(farm):
        event = AuditEvent.objects.get(action="user.change_password")
        assert STRONG not in json.dumps([event.before, event.after])


# --- isolation ----------------------------------------------------------------------------------


def test_another_farms_invitations_are_invisible(farm: Farm, farm_b: Farm, owner: Client) -> None:
    make_member(farm_b, "boss", role="owner")
    boss_b = sign_in(B, "boss")
    mine = invite(owner)
    assert boss_b.get("/api/invitations/", HTTP_HOST=B).json() == []
    assert post(boss_b, B, f"/api/invitations/{mine['id']}/revoke/", {}).status_code == 400
    assert owner.get("/api/invitations/", HTTP_HOST=A).json()[0]["state"] == "waiting"
