"""M7d: short lock after repeated failures, per farm username and per address (FR-U-10, 22.4)."""

from __future__ import annotations

import datetime
import json
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import SignInFailure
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
LIMIT = 5


def attempt(host: str, username: str, password: str, addr: str = "10.0.0.1") -> Any:
    return Client().post(
        "/api/auth/login/",
        json.dumps({"username": username, "password": password}),
        content_type="application/json",
        HTTP_HOST=host,
        REMOTE_ADDR=addr,
    )


def fail_times(host: str, username: str, n: int, addr: str = "10.0.0.1") -> None:
    for _ in range(n):
        assert attempt(host, username, "wrong-password-1", addr).status_code == 400


@pytest.fixture
def farm(farm_a: Farm) -> Farm:
    make_member(farm_a, "owner", role="owner")
    make_member(farm_a, "admin", role="admin")
    return farm_a


def age(farm: Farm, minutes: int) -> None:
    with farm_context(farm):
        SignInFailure.objects.update(at=timezone.now() - datetime.timedelta(minutes=minutes))


def test_five_wrong_passwords_lock_the_name_even_for_the_right_one(farm: Farm) -> None:
    fail_times(A, "admin", LIMIT - 1)
    assert attempt(A, "admin", PASSWORD).status_code == 200  # not locked yet (and clears)
    fail_times(A, "admin", LIMIT)
    locked = attempt(A, "admin", PASSWORD, addr="10.9.9.9")  # another address: the NAME is locked
    assert locked.status_code == 400
    age(farm, 16)  # the failures age out: the lock lifts by itself
    assert attempt(A, "admin", PASSWORD).status_code == 200


def test_a_locked_answer_equals_a_wrong_password_answer(farm: Farm) -> None:
    wrong = attempt(A, "admin", "wrong-password-1", addr="10.1.1.1")
    ghost = attempt(A, "no-such-person", "wrong-password-1", addr="10.1.1.2")
    fail_times(A, "owner", LIMIT, addr="10.1.1.3")
    locked = attempt(A, "owner", PASSWORD, addr="10.1.1.4")
    for r in (ghost, locked):
        assert (r.status_code, r.content) == (wrong.status_code, wrong.content)


def test_unknown_names_are_counted_too(farm: Farm) -> None:
    fail_times(A, "ghost-name", LIMIT)
    with farm_context(farm):
        assert SignInFailure.objects.filter(username="ghost-name").count() == LIMIT
        events = AuditEvent.objects.filter(action="signin.lockout")
        assert events.count() == 2  # the name and the address, each once


def test_five_names_from_one_address_lock_that_address(farm: Farm) -> None:
    for n in range(LIMIT):
        assert attempt(A, f"guess-{n}", "wrong-password-1", addr="10.2.2.2").status_code == 400
    assert attempt(A, "admin", PASSWORD, addr="10.2.2.2").status_code == 400  # same address
    assert attempt(A, "admin", PASSWORD, addr="10.2.2.3").status_code == 200  # another address


def test_a_lock_in_one_farm_never_touches_another(farm: Farm, farm_b: Farm) -> None:
    make_member(farm_b, "admin", role="owner")
    fail_times(A, "admin", LIMIT)
    assert attempt(A, "admin", PASSWORD).status_code == 400
    assert attempt(B, "admin", PASSWORD).status_code == 200  # same name, same address, other farm
    with farm_context(farm_b):
        assert SignInFailure.objects.count() == 0


def test_the_lock_is_audited_once_without_secrets(farm: Farm) -> None:
    fail_times(A, "admin", LIMIT + 3)
    with farm_context(farm):
        events = list(AuditEvent.objects.filter(action="signin.lockout"))
        assert len(events) == 2
        for e in events:
            assert e.actor_id is None and e.after["failures"] == LIMIT
            assert "wrong-password" not in json.dumps(e.after)
        assert {e.after["by"] for e in events} == {"username", "address"}


def test_a_good_sign_in_forgets_the_names_failures(farm: Farm) -> None:
    fail_times(A, "admin", LIMIT - 1, addr="10.3.3.1")
    assert attempt(A, "admin", PASSWORD, addr="10.3.3.2").status_code == 200
    fail_times(A, "admin", LIMIT - 1, addr="10.3.3.4")
    assert attempt(A, "admin", PASSWORD, addr="10.3.3.5").status_code == 200


def test_attempts_during_a_lock_do_not_extend_it(farm: Farm) -> None:
    fail_times(A, "admin", LIMIT)
    with farm_context(farm):
        before = SignInFailure.objects.count()
    for _ in range(4):
        attempt(A, "admin", "wrong-password-1")
    with farm_context(farm):
        assert SignInFailure.objects.count() == before


def test_old_failures_are_pruned(farm: Farm) -> None:
    fail_times(A, "admin", 2)
    age(farm, 60)
    attempt(A, "admin", "wrong-password-1")
    with farm_context(farm):
        assert SignInFailure.objects.count() == 1


def test_guessing_invitation_codes_locks_the_address(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    code = owner.post(
        "/api/invitations/",
        json.dumps({"role": "admin"}),
        content_type="application/json",
        HTTP_HOST=A,
    ).json()["code"]

    def join(c: str, addr: str, user: str = "newbie") -> Any:
        return Client().post(
            "/api/auth/join/",
            json.dumps({"code": c, "farm_username": user, "password": "a-very-long-secret-7"}),
            content_type="application/json",
            HTTP_HOST=A,
            REMOTE_ADDR=addr,
        )

    for n in range(LIMIT):
        r = join(f"AAAA-BBBB-CCCC-DDD{n}", "10.4.4.4")
        assert r.status_code == 400 and r.json()["detail"] == INVALID_INVITATION
    blocked = join(code, "10.4.4.4")  # the right code, from the locked address
    assert blocked.status_code == 400 and blocked.json()["detail"] == INVALID_INVITATION
    assert join(code, "10.4.4.5").status_code == 201  # another address is not affected
    with farm_context(farm):
        assert AuditEvent.objects.filter(action="invitation.lockout").exists()


def test_weak_passwords_on_the_join_page_do_not_count_as_guesses(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    code = owner.post(
        "/api/invitations/",
        json.dumps({"role": "admin"}),
        content_type="application/json",
        HTTP_HOST=A,
    ).json()["code"]
    for _ in range(LIMIT + 2):
        r = Client().post(
            "/api/auth/join/",
            json.dumps({"code": code, "farm_username": "newbie", "password": "short"}),
            content_type="application/json",
            HTTP_HOST=A,
            REMOTE_ADDR="10.5.5.5",
        )
        assert r.status_code == 400 and r.json()["detail"] != INVALID_INVITATION
    with farm_context(farm):
        assert SignInFailure.objects.count() == 0
