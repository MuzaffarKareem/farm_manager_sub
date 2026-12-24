"""M7e: support access (SRS 17.7, FR-U-17) and the audit-log browser (FR-U-18)."""

from __future__ import annotations

import datetime
import json
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts import support
from apps.accounts.models import Person, SupportAccessGrant
from apps.audit.models import AuditEvent
from apps.farms.context import farm_context
from apps.farms.models import Farm
from tests.accounts.helpers import PASSWORD, A, B, sign_in
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
PLATFORM = "platform.localhost"


def post(c: Client, host: str, url: str, data: Any) -> Any:
    return c.post(url, json.dumps(data), content_type="application/json", HTTP_HOST=host)


@pytest.fixture
def farm(farm_a: Farm) -> Farm:
    make_member(farm_a, "owner", role="owner")
    make_member(farm_a, "admin", role="admin")
    return farm_a


@pytest.fixture
def owner(farm: Farm) -> Client:
    return sign_in(A, "owner")


@pytest.fixture
def operator(farm: Farm) -> Person:
    return Person.objects.create_operator("ops1", PASSWORD, display_name="Ops One")


def enter(operator: Person, farm: Farm, host: str = A) -> Client:
    """The operator's way in: token from the platform address, exchanged on the farm's address."""
    platform = Client()
    platform.force_login(operator, backend="apps.accounts.backends.MembershipBackend")
    token = post(platform, PLATFORM, "/api/platform/support-token/", {"farm_id": farm.pk})
    assert token.status_code == 200, token.content
    client = Client()
    r = post(client, host, "/api/auth/support-enter/", {"token": token.json()["token"]})
    assert r.status_code == 200, r.content
    return client


# --- the Owner's switch -------------------------------------------------------------------------


def test_owner_allows_and_ends_support_and_it_is_audited(farm: Farm, owner: Client) -> None:
    assert owner.get("/api/support/", HTTP_HOST=A).json()["active"] is None
    r = post(owner, A, "/api/support/allow/", {})
    assert r.status_code == 201
    active = r.json()["active"]
    span = datetime.datetime.fromisoformat(active["ends_at"]) - datetime.datetime.fromisoformat(
        active["starts_at"]
    )
    assert span == datetime.timedelta(hours=24)  # the default
    assert post(owner, A, "/api/support/allow/", {}).status_code == 400  # already on
    assert post(owner, A, "/api/support/end/", {}).json()["active"] is None
    assert post(owner, A, "/api/support/end/", {}).status_code == 400
    for hours in (0, 73, "x"):
        assert post(owner, A, "/api/support/allow/", {"hours": hours}).status_code == 400
    assert post(owner, A, "/api/support/allow/", {"hours": 2}).status_code == 201
    with farm_context(farm):
        assert [e.action for e in AuditEvent.objects.filter(action__startswith="support.")] == [
            "support.allow",
            "support.end",
            "support.allow",
        ]


def test_admin_cannot_turn_support_on_or_see_it(farm: Farm) -> None:
    admin = sign_in(A, "admin")
    assert post(admin, A, "/api/support/allow/", {}).status_code == 403
    assert admin.get("/api/support/", HTTP_HOST=A).status_code == 403


# --- the operator -------------------------------------------------------------------------------


def test_no_token_without_a_grant_and_only_for_operators(
    farm: Farm, owner: Client, operator: Person
) -> None:
    platform = Client()
    platform.force_login(operator, backend="apps.accounts.backends.MembershipBackend")
    r = post(platform, PLATFORM, "/api/platform/support-token/", {"farm_id": farm.pk})
    assert r.status_code == 403 and "not allowed" in r.json()["detail"]
    assert (
        post(platform, PLATFORM, "/api/platform/support-token/", {"farm_id": "x"}).status_code
        == 400
    )
    member = Client()
    member.force_login(_person(farm, "admin"), backend="apps.accounts.backends.MembershipBackend")
    post(owner, A, "/api/support/allow/", {})
    assert (
        post(member, PLATFORM, "/api/platform/support-token/", {"farm_id": farm.pk}).status_code
        == 403
    )
    assert post(Client(), A, "/api/auth/support-enter/", {"token": "junk"}).status_code == 403


def _person(farm: Farm, username: str) -> Person:
    from apps.accounts.models import Membership

    with farm_context(farm):
        return Membership.objects.select_related("person").get(farm_username=username).person


def test_operator_reads_but_cannot_post_and_everything_is_logged(
    farm: Farm, owner: Client, operator: Person
) -> None:
    post(owner, A, "/api/support/allow/", {})
    ops = enter(operator, farm)
    me = ops.get("/api/auth/me/", HTTP_HOST=A).json()
    assert me["role"] == "support" and me["support"]["operator"] == "ops1"
    assert "sales.view" in me["permissions"] and "approvals.decide" not in me["permissions"]
    assert ops.get("/api/sales/invoices/", HTTP_HOST=A).status_code == 200
    assert ops.get("/api/users/", HTTP_HOST=A).status_code == 200
    attempts = [
        (
            "/api/users/",
            {"farm_username": "evil1", "password": "a-very-long-secret-7", "role": "admin"},
        ),
        ("/api/sales/invoices/", {}),
        ("/api/approvals/INV/1/approve/", {}),
        ("/api/auth/change-password/", {"current_password": PASSWORD, "new_password": "x"}),
    ]
    for url, data in attempts:
        r = post(ops, A, url, data)
        assert r.status_code == 403 and "read-only" in r.json()["detail"], url
    with farm_context(farm):
        events = list(AuditEvent.objects.filter(action="support.request").order_by("id"))
        # me, invoices, users, four blocked posts: every request, including the blocked ones
        assert len(events) == 3 + len(attempts)
        assert {e.actor_id for e in events} == {operator.pk}
        assert {e.after["operator"] for e in events} == {"ops1"}
        assert [e.after["method"] for e in events].count("POST") == len(attempts)
        assert AuditEvent.objects.filter(action="support.enter").count() == 1
    seen = owner.get("/api/audit/?q=support.request&page_size=100", HTTP_HOST=A).json()
    assert seen["total"] == len(events) and {r["user"] for r in seen["rows"]} == {"Support: ops1"}


def test_the_owner_ending_support_ends_the_operators_session(
    farm: Farm, owner: Client, operator: Person
) -> None:
    post(owner, A, "/api/support/allow/", {})
    ops = enter(operator, farm)
    assert ops.get("/api/sales/invoices/", HTTP_HOST=A).status_code == 200
    post(owner, A, "/api/support/end/", {})
    assert ops.get("/api/sales/invoices/", HTTP_HOST=A).status_code in (401, 403)
    assert ops.get("/api/auth/me/", HTTP_HOST=A).status_code in (401, 403)


def test_a_grant_ends_by_itself(farm: Farm, owner: Client, operator: Person) -> None:
    post(owner, A, "/api/support/allow/", {"hours": 1})
    ops = enter(operator, farm)
    now = timezone.now()
    SupportAccessGrant.objects.update(
        starts_at=now - datetime.timedelta(hours=2), ends_at=now - datetime.timedelta(seconds=1)
    )
    assert ops.get("/api/sales/invoices/", HTTP_HOST=A).status_code in (401, 403)
    assert owner.get("/api/support/", HTTP_HOST=A).json()["active"] is None


def test_tokens_are_short_lived_and_for_one_farm(
    farm: Farm, farm_b: Farm, owner: Client, operator: Person, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_member(farm_b, "boss", role="owner")
    post(owner, A, "/api/support/allow/", {})
    platform = Client()
    platform.force_login(operator, backend="apps.accounts.backends.MembershipBackend")
    token = post(platform, PLATFORM, "/api/platform/support-token/", {"farm_id": farm.pk}).json()[
        "token"
    ]
    # Farm B never allowed support: no token for B, and A's token is useless on B's address.
    assert (
        post(platform, PLATFORM, "/api/platform/support-token/", {"farm_id": farm_b.pk}).status_code
        == 403
    )
    assert post(Client(), B, "/api/auth/support-enter/", {"token": token}).status_code == 403
    monkeypatch.setattr(support, "TOKEN_SECONDS", -1)  # every token is now too old
    assert post(Client(), A, "/api/auth/support-enter/", {"token": token}).status_code == 403
    monkeypatch.undo()
    assert post(Client(), A, "/api/auth/support-enter/", {"token": token}).status_code == 200
    boss = sign_in(B, "boss")
    assert boss.get("/api/support/", HTTP_HOST=B).json()["active"] is None
    with farm_context(farm_b):
        assert not AuditEvent.objects.filter(action__startswith="support.").exists()


# --- the audit-log browser ----------------------------------------------------------------------


def _make_events(owner: Client) -> None:
    for name in ("zed1", "zed2", "zed3"):
        r = post(
            owner,
            A,
            "/api/users/",
            {"farm_username": name, "password": "a-very-long-secret-7", "role": "admin"},
        )
        assert r.status_code == 201


def test_audit_log_is_newest_first_paged_and_filtered(farm: Farm, owner: Client) -> None:
    _make_events(owner)
    data = owner.get("/api/audit/?page_size=2", HTTP_HOST=A).json()
    assert data["total"] == 3 and data["pages"] == 2 and len(data["rows"]) == 2
    assert [r["after"]["farm_username"] for r in data["rows"]] == ["zed3", "zed2"]
    assert data["rows"][0]["user"] == "owner" and data["rows"][0]["action"] == "user.add"
    page2 = owner.get("/api/audit/?page_size=2&page=2", HTTP_HOST=A).json()
    assert [r["after"]["farm_username"] for r in page2["rows"]] == ["zed1"]
    assert owner.get("/api/audit/?page=99&page_size=2", HTTP_HOST=A).json()["page"] == 2
    text = owner.get("/api/audit/?q=ZED2", HTTP_HOST=A).json()
    assert [r["after"]["farm_username"] for r in text["rows"]] == ["zed2"]
    assert owner.get("/api/audit/?user=owner", HTTP_HOST=A).json()["total"] == 3
    assert owner.get("/api/audit/?user=nobody", HTTP_HOST=A).json()["total"] == 0
    today = timezone.localdate().isoformat()
    assert owner.get(f"/api/audit/?from={today}&to={today}", HTTP_HOST=A).json()["total"] == 3
    assert owner.get("/api/audit/?to=2000-01-01", HTTP_HOST=A).json()["total"] == 0
    assert owner.get("/api/audit/?from=junk", HTTP_HOST=A).status_code == 200


def test_audit_log_is_read_only_and_per_farm(farm: Farm, farm_b: Farm, owner: Client) -> None:
    _make_events(owner)
    make_member(farm_b, "boss", role="owner")
    boss = sign_in(B, "boss")
    assert boss.get("/api/audit/", HTTP_HOST=B).json()["total"] == 0
    admin = sign_in(A, "admin")
    assert admin.get("/api/audit/", HTTP_HOST=A).json()["total"] == 3  # Admin may read
    for method in ("post", "put", "patch", "delete"):
        assert getattr(owner, method)("/api/audit/", HTTP_HOST=A).status_code in (403, 405)
