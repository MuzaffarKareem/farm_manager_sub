"""M9g: two-step sign-in (FR-U-11, D7)."""

from __future__ import annotations

import json
from io import StringIO
from typing import Any

import pyotp
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client

from apps.accounts import twostep
from apps.accounts.models import Person, TwoStep
from apps.farms.context import farm_context
from apps.farms.starter import apply_starter_template
from apps.subscriptions.models import PlanFeature, Subscription
from tests.accounts.helpers import PASSWORD, A, sign_in
from tests.conftest import make_farm, make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]


def post(c: Client, path: str, data: dict[str, Any], host: str = A) -> Any:
    return c.post(path, json.dumps(data), content_type="application/json", HTTP_HOST=host)


def login(username: str, code: str | None = None, password: str = PASSWORD) -> Any:
    body: dict[str, Any] = {"username": username, "password": password}
    if code is not None:
        body["code"] = code
    c = Client()
    r = post(c, "/api/auth/login/", body)
    r.client = c
    return r


def set_up(c: Client) -> tuple[str, list[str]]:
    s = post(c, "/api/auth/two-step/setup/", {}).json()
    assert s["uri"].startswith("otpauth://totp/") and len(s["secret"]) >= 16
    r = post(c, "/api/auth/two-step/confirm/", {"code": pyotp.TOTP(s["secret"]).now()})
    assert r.status_code == 200, r.content
    return s["secret"], r.json()["backup_codes"]


@pytest.fixture
def farm() -> Any:
    f = make_farm("Alpha", A)
    with farm_context(f):
        apply_starter_template()
    make_member(f, "owner1", role="owner")
    return f


def fresh(secret: str) -> str:
    """A valid code right now. Set-up used up this time step, so forget it (tests only)."""
    TwoStep.objects.filter(secret=secret).update(last_step=0)
    return pyotp.TOTP(secret).now()


def test_setup_needs_a_confirming_code_and_shows_backup_codes_once(farm: Any) -> None:
    c = sign_in(A, "owner1")
    assert c.get("/api/auth/two-step/", HTTP_HOST=A).json()["enabled"] is False
    secret = post(c, "/api/auth/two-step/setup/", {}).json()["secret"]
    # Half-finished: not on yet, so sign-in still needs no code.
    assert login("owner1").status_code == 200
    assert post(c, "/api/auth/two-step/confirm/", {"code": "000000"}).status_code == 400
    r = post(c, "/api/auth/two-step/confirm/", {"code": pyotp.TOTP(secret).now()})
    codes = r.json()["backup_codes"]
    assert len(codes) == 8 and len(set(codes)) == 8
    status = c.get("/api/auth/two-step/", HTTP_HOST=A).json()
    assert status == {"enabled": True, "backup_codes_left": 8}
    assert post(c, "/api/auth/two-step/setup/", {}).status_code == 400  # already on
    assert c.get("/api/auth/me/", HTTP_HOST=A).json()["two_step"]["enabled"] is True


def test_sign_in_needs_the_code_after_the_password_is_right(farm: Any) -> None:
    secret, _ = set_up(sign_in(A, "owner1"))
    asked = login("owner1")
    assert asked.status_code == 400 and asked.json()["code_required"] is True
    wrong_pass = login("owner1", password="nope-nope-nope")
    assert wrong_pass.json() == {"detail": "Wrong username or password."}  # no hint about the code
    assert login("owner1", "123456").status_code == 400
    ok = login("owner1", fresh(secret))
    assert ok.status_code == 200
    assert ok.client.get("/api/auth/me/", HTTP_HOST=A).status_code == 200


def test_a_code_cannot_be_used_twice_and_wrong_codes_lock_the_name(farm: Any) -> None:
    secret, _ = set_up(sign_in(A, "owner1"))
    person = Person.objects.get(two_step__secret=secret)
    code = fresh(secret)
    assert twostep.verify(person, code) is True
    assert twostep.verify(person, code) is False  # the same code again
    for _ in range(5):
        assert login("owner1", "000000").status_code == 400
    # Locked: even a right code now gets the plain wrong-password answer.
    locked = login("owner1", fresh(secret))
    assert locked.status_code == 400 and locked.json() == {"detail": "Wrong username or password."}


def test_backup_codes_work_once_each(farm: Any) -> None:
    _, backups = set_up(sign_in(A, "owner1"))
    assert login("owner1", backups[0]).status_code == 200
    assert login("owner1", backups[0]).status_code == 400  # used up
    assert login("owner1", backups[1].upper()).status_code == 200
    assert TwoStep.objects.get().backup_hashes.__len__() == 6
    assert backups[0] not in str(TwoStep.objects.get().backup_hashes)  # stored hashed


def test_turning_it_off_needs_password_and_a_code(farm: Any) -> None:
    c = sign_in(A, "owner1")
    secret, backups = set_up(c)
    assert (
        post(
            c, "/api/auth/two-step/disable/", {"password": "wrong-wrong-1", "code": backups[0]}
        ).status_code
        == 400
    )
    assert (
        post(c, "/api/auth/two-step/disable/", {"password": PASSWORD, "code": "000000"}).status_code
        == 400
    )
    assert TwoStep.objects.exists()
    assert (
        post(
            c, "/api/auth/two-step/disable/", {"password": PASSWORD, "code": backups[1]}
        ).status_code
        == 200
    )
    assert not TwoStep.objects.exists()
    assert login("owner1").status_code == 200


def test_the_owner_must_set_it_up_when_the_plan_requires_it(farm: Any) -> None:
    plan_ids = Subscription.objects.filter(farm=farm).values("plan_id")
    PlanFeature.objects.filter(plan_id__in=plan_ids, key="two_step").update(value="required_owner")
    make_member(farm, "admin1", role="admin")
    c = sign_in(A, "owner1")
    me = c.get("/api/auth/me/", HTTP_HOST=A).json()
    assert me["two_step"] == {"enabled": False, "required": True}
    blocked = c.get("/api/masters/customers/", HTTP_HOST=A)
    assert blocked.status_code == 403 and blocked.json()["two_step_required"] is True
    secret, _ = set_up(c)
    assert c.get("/api/masters/customers/", HTTP_HOST=A).status_code == 200
    # The Owner cannot switch it off again while the plan requires it.
    r = post(c, "/api/auth/two-step/disable/", {"password": PASSWORD, "code": fresh(secret)})
    assert r.status_code == 400 and "requires" in r.json()["detail"]
    # Others are not forced.
    admin = sign_in(A, "admin1")
    assert admin.get("/api/masters/customers/", HTTP_HOST=A).status_code == 200
    assert admin.get("/api/auth/me/", HTTP_HOST=A).json()["two_step"]["required"] is False


def test_the_secret_is_never_shown_after_setup(farm: Any) -> None:
    c = sign_in(A, "owner1")
    secret, _ = set_up(c)
    for path in ("/api/auth/two-step/", "/api/auth/me/"):
        assert secret not in c.get(path, HTTP_HOST=A).content.decode()


def test_operator_sign_in_with_two_step() -> None:
    Person.objects.create_operator("ops1", "operator-long-pass-1")
    host = "platform.localhost"
    c = Client()

    def sign(code: str | None = None) -> Any:
        body = {"login_name": "ops1", "password": "operator-long-pass-1"}
        if code:
            body["code"] = code
        return post(c, "/api/platform/login/", body, host)

    assert sign().status_code == 200
    secret = post(c, "/api/platform/two-step/setup/", {}, host).json()["secret"]
    r = post(c, "/api/platform/two-step/confirm/", {"code": pyotp.TOTP(secret).now()}, host)
    assert r.status_code == 200 and len(r.json()["backup_codes"]) == 8
    post(c, "/api/platform/logout/", {}, host)
    again = sign()
    assert again.status_code == 400 and again.json()["code_required"] is True
    assert sign("111111").status_code == 400
    assert sign(r.json()["backup_codes"][0]).status_code == 200
    assert c.get("/api/platform/me/", HTTP_HOST=host).status_code == 200


def test_reset_command_switches_it_off_for_one_person(farm: Any) -> None:
    set_up(sign_in(A, "owner1"))
    make_member(farm, "admin1", role="admin")
    set_up(sign_in(A, "admin1"))
    out = StringIO()
    call_command("reset_two_step", host=A, username="owner1", stdout=out)
    assert "switched off" in out.getvalue()
    assert TwoStep.objects.count() == 1
    assert login("owner1").status_code == 200
    assert login("admin1").status_code == 400
    with pytest.raises(CommandError):
        call_command("reset_two_step", host=A, username="ghost")
    with pytest.raises(CommandError):
        call_command("reset_two_step")
