"""Request flow: sign-in, sessions (T8), whole-database tools (T11), first statement (T4d)."""

from __future__ import annotations

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import Person
from apps.farms.models import Farm
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]

A, B = "farm-a.localhost", "farm-b.localhost"
PASSWORD = "correct-horse-1"


def login(client: Client, host: str, username: str = "bilal", password: str = PASSWORD):  # type: ignore[no-untyped-def]
    return client.post(
        "/api/auth/login/",
        {"username": username, "password": password},
        content_type="application/json",
        HTTP_HOST=host,
    )


def test_sign_in_and_me(farm_a: Farm) -> None:
    make_member(farm_a, "bilal", role="owner")
    client = Client()
    assert login(client, A).status_code == 200
    me = client.get("/api/auth/me/", HTTP_HOST=A)
    assert me.status_code == 200
    body = me.json()
    assert body.pop("permissions")  # the Owner holds every code (see tests/accounts)
    assert body.pop("features")["export"]  # what the plan includes (tests/subscriptions)
    banner = body["subscription"]["banner"]  # Django caches .json(): read before popping
    assert body.pop("subscription") == {"state": "trial", "banner": banner}
    assert body.pop("must_change_password") is False
    assert body.pop("branding")["name"] == "Farm A"
    assert body.pop("currency_label") == ""
    assert body.pop("announcements") == []
    assert body.pop("two_step") == {"enabled": False, "required": False}
    assert banner.startswith("Trial: ")
    assert body == {
        "farm_username": "bilal",
        "role": "owner",
        "role_name": "Owner",
        "farm": "Farm A",
        "address": "",
        "phone": "",
    }


def test_wrong_name_wrong_password_and_wrong_farm_give_the_same_answer(
    farm_a: Farm, farm_b: Farm
) -> None:
    make_member(farm_a, "bilal")
    answers = {
        (r.status_code, r.content)
        for r in (
            login(Client(), A, password="wrong-password-1"),
            login(Client(), A, username="nobody"),
            login(Client(), B),  # right credentials, but this person is not in Farm B
        )
    }
    assert len(answers) == 1


def test_login_is_csrf_protected(farm_a: Farm) -> None:
    make_member(farm_a, "bilal")
    client = Client(enforce_csrf_checks=True)
    assert login(client, A).status_code == 403
    client.get("/api/auth/csrf/", HTTP_HOST=A)
    token = client.cookies["csrftoken"].value
    ok = client.post(
        "/api/auth/login/",
        {"username": "bilal", "password": PASSWORD},
        content_type="application/json",
        HTTP_HOST=A,
        HTTP_X_CSRFTOKEN=token,
    )
    assert ok.status_code == 200


def test_t8_farm_a_session_is_refused_on_farm_b(farm_a: Farm, farm_b: Farm) -> None:
    person = make_member(farm_a, "bilal")
    make_member(farm_b, "bilal2")  # someone else in B
    client = Client()
    assert login(client, A).status_code == 200
    assert client.get("/api/auth/me/", HTTP_HOST=A).status_code == 200
    # Replay the very same session cookie on Farm B's address.
    stolen = Client()
    stolen.cookies = client.cookies
    assert stolen.get("/api/auth/me/", HTTP_HOST=B).status_code in (401, 403)
    # Even a person who IS in both farms is refused: the session belongs to Farm A.
    from apps.accounts.models import Membership
    from apps.farms.context import farm_context

    with farm_context(farm_b):
        Membership.objects.create(person=person, role="admin", farm_username="bilal-in-b")
    again = Client()
    again.cookies = client.cookies
    assert again.get("/api/auth/me/", HTTP_HOST=B).status_code in (401, 403)


def test_unknown_address_is_a_neutral_404(farm_a: Farm) -> None:
    r = Client().get("/api/auth/me/", HTTP_HOST="nobody.localhost")
    assert r.status_code == 404
    assert r.content == b"Not found"


def test_health_check_needs_no_farm(transactional_db: None) -> None:
    assert Client().get("/health/", HTTP_HOST="nobody.localhost").status_code == 200


def test_t11_admin_and_platform_tools_are_not_reachable_on_a_farm_address(farm_a: Farm) -> None:
    make_member(farm_a, "boss", role="owner")
    client = Client()
    assert login(client, A, username="boss").status_code == 200
    assert client.get("/admin/", HTTP_HOST=A).status_code == 404
    assert client.get("/admin/login/", HTTP_HOST=A).status_code == 404


def test_platform_address_serves_admin_but_a_farm_person_cannot_use_it(farm_a: Farm) -> None:
    make_member(farm_a, "boss", role="owner")
    client = Client()
    assert login(client, A, username="boss").status_code == 200
    r = client.get("/admin/", HTTP_HOST="platform.localhost")
    assert r.status_code in (301, 302)  # redirected to the admin login, not served
    assert Person.objects.filter(is_platform=True).count() == 0


def test_t4d_first_farm_statement_is_set_config_and_runs_in_one_transaction(farm_a: Farm) -> None:
    make_member(farm_a, "bilal")
    client = Client()
    login(client, A)
    with CaptureQueriesContext(connection) as ctx:
        assert client.get("/api/auth/me/", HTTP_HOST=A).status_code == 200
    sqls = [q["sql"] for q in ctx.captured_queries]
    first_set = next(i for i, s in enumerate(sqls) if "set_config('app.farm_id'" in s)
    # Before it only the platform address lookup may run; nothing touches farm data.
    for s in sqls[:first_set]:
        if s == "BEGIN":
            continue
        assert "farms_farmdomain" in s or "farms_farm" in s, s
    # A farm table is only ever read after the setting is made.
    assert any("accounts_membership" in s for s in sqls[first_set:])
    assert not any("accounts_membership" in s for s in sqls[:first_set])
    # And the setting is transaction-local.
    assert "set_config('app.farm_id', '" in sqls[first_set] and ", true)" in sqls[first_set]


def test_failed_request_rolls_back_the_farm_transaction(farm_a: Farm) -> None:
    from django.http import HttpResponse
    from django.test import RequestFactory

    from apps.audit.models import AuditEvent
    from apps.audit.services import record
    from apps.farms.context import farm_context
    from apps.farms.middleware import FarmMiddleware

    def broken_view(request):  # type: ignore[no-untyped-def]
        record(None, "should.roll.back")
        return HttpResponse("boom", status=500)

    request = RequestFactory().get("/x", HTTP_HOST=A)
    FarmMiddleware(broken_view)(request)
    with farm_context(farm_a):
        assert not AuditEvent.objects.filter(action="should.roll.back").exists()


def test_sign_in_page_info_shows_only_this_farms_name(farm_a: Farm, farm_b: Farm) -> None:
    a = Client().get("/api/auth/farm/", HTTP_HOST=A).json()
    b = Client().get("/api/auth/farm/", HTTP_HOST=B).json()
    assert a["name"] == "Farm A" and b["name"] == "Farm B"
