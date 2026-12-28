"""M9f: trusted-proxy client address, announcements on farm screens, own-domain requests."""

from __future__ import annotations

import datetime
import json
from typing import Any

import pytest
from django.test import Client, RequestFactory
from django.utils import timezone

from apps.accounts.models import Person
from apps.audit.models import AuditEvent
from apps.console.models import Announcement, DomainRequest
from apps.core.clientaddr import client_address
from apps.farms.context import farm_context
from apps.farms.models import Farm, FarmDomain
from apps.farms.starter import apply_starter_template
from apps.subscriptions.models import PlanFeature, PlatformAuditEvent, Subscription
from tests.accounts.helpers import A, B, sign_in
from tests.conftest import make_farm, make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
P = "platform.localhost"


def j(c: Client, method: str, url: str, data: Any, host: str) -> Any:
    fn = getattr(c, method)
    return fn(url, json.dumps(data), content_type="application/json", HTTP_HOST=host)


def operator() -> Client:
    Person.objects.create_operator("ops1", "operator-long-pass-1")
    c = Client()
    assert (
        j(
            c,
            "post",
            "/api/platform/login/",
            {"login_name": "ops1", "password": "operator-long-pass-1"},
            P,
        ).status_code
        == 200
    )
    return c


def farm_owner(name: str, host: str) -> tuple[Farm, Client]:
    farm = make_farm(name, host)
    with farm_context(farm):
        apply_starter_template()
    make_member(farm, "owner1", role="owner")
    return farm, sign_in(host, "owner1")


# --- trusted proxy ------------------------------------------------------------------------------


def req(remote: str, xff: str | None = None) -> Any:
    request = RequestFactory().get("/")
    request.META["REMOTE_ADDR"] = remote
    if xff is not None:
        request.META["HTTP_X_FORWARDED_FOR"] = xff
    return request


def test_zero_proxies_means_remote_addr_only_and_forged_headers_do_nothing(settings: Any) -> None:
    settings.TRUSTED_PROXY_COUNT = 0
    assert client_address(req("10.0.0.9", "1.2.3.4")) == "10.0.0.9"
    assert client_address(req("10.0.0.9")) == "10.0.0.9"


def test_with_proxies_the_nth_from_the_right_is_used(settings: Any) -> None:
    settings.TRUSTED_PROXY_COUNT = 1
    # the proxy appended the real caller on the right; the forged left part is ignored
    assert client_address(req("10.0.0.9", "6.6.6.6, 7.7.7.7, 203.0.113.5")) == "203.0.113.5"
    settings.TRUSTED_PROXY_COUNT = 2
    assert client_address(req("10.0.0.9", "6.6.6.6, 203.0.113.5, 10.0.0.4")) == "203.0.113.5"


def test_a_short_or_bad_header_falls_back_to_remote_addr(settings: Any) -> None:
    settings.TRUSTED_PROXY_COUNT = 2
    assert client_address(req("10.0.0.9", "203.0.113.5")) == "10.0.0.9"  # skipped a proxy
    assert client_address(req("10.0.0.9")) == "10.0.0.9"
    settings.TRUSTED_PROXY_COUNT = 1
    assert client_address(req("10.0.0.9", "not-an-address")) == "10.0.0.9"
    assert client_address(req("10.0.0.9", "2001:db8::1")) == "2001:db8::1"


def test_sign_in_lock_follows_the_real_address_not_forged_headers(settings: Any) -> None:
    settings.TRUSTED_PROXY_COUNT = 1
    make_farm("F", A)
    c = Client()
    for i in range(5):  # the attacker rotates the forged left part and uses five different names
        r = c.post(
            "/api/auth/login/",
            json.dumps({"username": f"ghost{i}", "password": "wrong-wrong-1"}),
            content_type="application/json",
            HTTP_HOST=A,
            REMOTE_ADDR="10.0.0.9",
            HTTP_X_FORWARDED_FOR=f"9.9.9.{i}, 203.0.113.50",
        )
        assert r.status_code == 400
    locked = c.post(
        "/api/auth/login/",
        json.dumps({"username": "another", "password": "wrong-wrong-1"}),
        content_type="application/json",
        HTTP_HOST=A,
        REMOTE_ADDR="10.0.0.9",
        HTTP_X_FORWARDED_FOR="1.1.1.1, 203.0.113.50",
    )
    from apps.accounts.models import SignInFailure

    with farm_context(Farm.objects.get(name="F")):
        assert set(SignInFailure.objects.values_list("address", flat=True)) == {"203.0.113.50"}
    assert locked.status_code == 400


# --- announcements ------------------------------------------------------------------------------


def test_announcements_show_on_the_right_farms_screens_only_while_live() -> None:
    fa, owner_a = farm_owner("Alpha", A)
    fb, owner_b = farm_owner("Bravo", B)
    ops = operator()
    j(ops, "post", "/api/platform/announcements/", {"text": "Maintenance tonight"}, P)
    j(
        ops,
        "post",
        "/api/platform/announcements/",
        {"text": "Only for Alpha <b>x</b>", "farm_id": fa.pk},
        P,
    )
    now = timezone.now()
    Announcement.objects.create(text="Future", starts_at=now + datetime.timedelta(days=1))
    Announcement.objects.create(
        text="Expired",
        starts_at=now - datetime.timedelta(days=3),
        ends_at=now - datetime.timedelta(days=1),
    )
    texts_a = [a["text"] for a in owner_a.get("/api/auth/me/", HTTP_HOST=A).json()["announcements"]]
    texts_b = [a["text"] for a in owner_b.get("/api/auth/me/", HTTP_HOST=B).json()["announcements"]]
    assert texts_a == [
        "Only for Alpha <b>x</b>",
        "Maintenance tonight",
    ]  # plain text; the screen escapes
    assert texts_b == ["Maintenance tonight"]
    ending = Announcement.objects.get(text="Maintenance tonight")
    j(ops, "post", f"/api/platform/announcements/{ending.pk}/end/", {}, P)
    assert owner_b.get("/api/auth/me/", HTTP_HOST=B).json()["announcements"] == []


# --- own domain ---------------------------------------------------------------------------------


def set_feature(farm: Farm, value: str) -> None:
    plan_id = Subscription.objects.get(farm=farm).plan_id
    PlanFeature.objects.update_or_create(
        plan_id=plan_id, key="own_domain", defaults={"value": value}
    )


def test_a_plan_without_own_domain_cannot_ask() -> None:
    farm, owner = farm_owner("Alpha", A)
    set_feature(farm, "off")
    page = owner.get("/api/onboarding/domain/", HTTP_HOST=A).json()
    assert page["allowed"] is False and page["addresses"] == [A] and page["request"] is None
    assert (
        j(owner, "post", "/api/onboarding/domain/", {"host": "eggs.example.com"}, A).status_code
        == 400
    )
    assert not DomainRequest.objects.exists()


@pytest.mark.parametrize(
    "bad",
    ["", "nodots", "-bad.example.com", "has space.example.com", "x.y", "a..b.com", "http://eggs.example.com",
     "eggs.localhost", "platform.localhost", "1.2.3.4", "ünï.example.com"],
)  # fmt: skip
def test_bad_domains_are_refused(bad: str) -> None:
    farm, owner = farm_owner("Alpha", A)
    set_feature(farm, "on")
    r = j(owner, "post", "/api/onboarding/domain/", {"host": bad}, A)
    assert r.status_code == 400 and r.json()["detail"], bad
    assert not DomainRequest.objects.exists()


def test_request_approve_and_the_farm_answers_on_its_own_domain() -> None:
    farm, owner = farm_owner("Alpha", A)
    set_feature(farm, "on")
    made = j(owner, "post", "/api/onboarding/domain/", {"host": " Eggs.Example.com "}, A)
    assert made.status_code == 200 and made.json()["request"] == {
        "host": "eggs.example.com",
        "status": "pending",
    }
    again = j(owner, "post", "/api/onboarding/domain/", {"host": "other.example.com"}, A)
    assert again.status_code == 400 and "waiting" in again.json()["detail"]
    assert Client().get("/api/auth/farm/", HTTP_HOST="eggs.example.com").status_code in (
        400,
        404,
    )  # not yet
    ops = operator()
    rows = ops.get("/api/platform/domains/", HTTP_HOST=P).json()
    assert [(r["farm"], r["host"], r["status"]) for r in rows] == [
        ("Alpha", "eggs.example.com", "pending")
    ]
    ok = j(ops, "post", f"/api/platform/domains/{rows[0]['id']}/approve/", {}, P)
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    assert FarmDomain.objects.filter(farm=farm, host="eggs.example.com").exists()
    pub = Client().get("/api/auth/farm/", HTTP_HOST="eggs.example.com").json()
    assert pub["name"] == "Alpha"
    assert (
        j(ops, "post", f"/api/platform/domains/{rows[0]['id']}/reject/", {}, P).status_code == 400
    )  # decided
    assert (
        PlatformAuditEvent.objects.filter(
            action__in=["domain.requested", "domain.approved"]
        ).count()
        == 2
    )
    page = owner.get("/api/onboarding/domain/", HTTP_HOST=A).json()
    assert sorted(page["addresses"]) == sorted([A, "eggs.example.com"])


def test_reject_leaves_no_address_and_the_owner_may_ask_again() -> None:
    farm, owner = farm_owner("Alpha", A)
    set_feature(farm, "on")
    j(owner, "post", "/api/onboarding/domain/", {"host": "eggs.example.com"}, A)
    ops = operator()
    rid = ops.get("/api/platform/domains/", HTTP_HOST=P).json()[0]["id"]
    assert (
        j(ops, "post", f"/api/platform/domains/{rid}/reject/", {}, P).json()["status"] == "rejected"
    )
    assert not FarmDomain.objects.filter(host="eggs.example.com").exists()
    assert (
        j(owner, "post", "/api/onboarding/domain/", {"host": "eggs2.example.com"}, A).status_code
        == 200
    )
    assert j(ops, "post", "/api/platform/domains/99999/approve/", {}, P).status_code == 404
    assert j(ops, "post", f"/api/platform/domains/{rid}/explode/", {}, P).status_code == 404


def test_one_farm_cannot_take_an_address_another_farm_has_or_asked_for() -> None:
    fa, owner_a = farm_owner("Alpha", A)
    fb = make_farm("Bravo", B)
    make_member(fb, "owner1", role="owner")
    owner_b = sign_in(B, "owner1")
    set_feature(fa, "on")
    FarmDomain.objects.create(farm=fb, host="taken.example.com")
    assert (
        j(owner_a, "post", "/api/onboarding/domain/", {"host": "taken.example.com"}, A).status_code
        == 400
    )
    j(owner_a, "post", "/api/onboarding/domain/", {"host": "wanted.example.com"}, A)
    set_feature(fb, "on")
    assert (
        j(owner_b, "post", "/api/onboarding/domain/", {"host": "wanted.example.com"}, B).status_code
        == 400
    )


def test_only_the_owner_may_ask_for_a_domain() -> None:
    farm, _ = farm_owner("Alpha", A)
    set_feature(farm, "on")
    make_member(farm, "admin1", role="admin")
    admin = sign_in(A, "admin1")
    assert (
        j(admin, "post", "/api/onboarding/domain/", {"host": "eggs.example.com"}, A).status_code
        == 403
    )
    assert admin.get("/api/onboarding/domain/", HTTP_HOST=A).status_code == 403
    with farm_context(farm):
        assert not AuditEvent.objects.filter(action="domain.requested").exists()


def test_allowed_hosts_follow_the_farm_addresses_without_a_restart(settings: Any) -> None:
    from django.core.exceptions import DisallowedHost
    from django.http import HttpRequest

    def accepts(host: str) -> bool:
        request = HttpRequest()
        request.META["HTTP_HOST"] = host
        try:
            request.get_host()
        except DisallowedHost:
            return False
        return True

    farm = make_farm("Alpha", A)
    assert not accepts("eggs.example.com")
    domain = FarmDomain.objects.create(farm=farm, host="Eggs.Example.com")
    assert (
        accepts("eggs.example.com")
        and accepts("farm-a.localhost")
        and not accepts("evil.example.org")
    )
    domain.delete()
    assert not accepts("eggs.example.com")
