"""M10b: request throttling per signed-in person and per address."""

from __future__ import annotations

from typing import Any

import pytest
from django.test import Client

from apps.farms.context import farm_context
from apps.farms.starter import apply_starter_template
from tests.accounts.helpers import A, sign_in
from tests.conftest import make_farm, make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]


def two_people() -> tuple[Client, Client]:
    farm = make_farm("F", A)
    with farm_context(farm):
        apply_starter_template()
    make_member(farm, "owner1", role="owner")
    make_member(farm, "admin2", role="admin")
    return sign_in(A, "owner1"), sign_in(A, "admin2")


def test_a_person_over_the_ceiling_gets_429_and_others_are_unaffected(settings: Any) -> None:
    one, two = two_people()
    settings.THROTTLE_USER_RATE = "3/min"
    for _ in range(3):
        assert one.get("/api/auth/me/", HTTP_HOST=A).status_code == 200
    blocked = one.get("/api/auth/me/", HTTP_HOST=A)
    assert blocked.status_code == 429 and "throttled" in blocked.json()["detail"].lower()
    assert two.get("/api/auth/me/", HTTP_HOST=A).status_code == 200


def test_one_address_is_counted_across_people_and_anonymous_calls(settings: Any) -> None:
    one, two = two_people()
    from django.core.cache import cache

    cache.clear()  # the sign-ins above were counted too; start this address from nothing
    settings.THROTTLE_ADDRESS_RATE = "4/min"
    anon = Client()
    codes = [
        anon.get("/api/auth/csrf/", HTTP_HOST=A).status_code,
        one.get("/api/auth/me/", HTTP_HOST=A).status_code,
        two.get("/api/auth/me/", HTTP_HOST=A).status_code,
        anon.get("/api/auth/farm/", HTTP_HOST=A).status_code,
        anon.get("/api/auth/farm/", HTTP_HOST=A).status_code,
    ]
    assert codes == [200, 200, 200, 200, 429]


def test_the_ceiling_follows_the_real_address_behind_a_proxy(settings: Any) -> None:
    make_farm("F", A)
    settings.TRUSTED_PROXY_COUNT = 1
    settings.THROTTLE_ADDRESS_RATE = "2/min"
    c = Client()

    def call(xff: str) -> int:
        return c.get(
            "/api/auth/farm/", HTTP_HOST=A, REMOTE_ADDR="10.0.0.9", HTTP_X_FORWARDED_FOR=xff
        ).status_code

    assert [call("6.6.6.6, 203.0.113.1"), call("7.7.7.7, 203.0.113.1")] == [200, 200]
    assert call("8.8.8.8, 203.0.113.1") == 429  # rotating the forged part does not help
    assert call("8.8.8.8, 203.0.113.2") == 200  # a different real caller has its own count


def test_the_health_check_is_not_throttled(settings: Any) -> None:
    make_farm("F", A)
    settings.THROTTLE_ADDRESS_RATE = "1/min"
    c = Client()
    assert [c.get("/health/", HTTP_HOST=A).status_code for _ in range(4)] == [200] * 4


def test_the_platform_console_is_throttled_too(settings: Any) -> None:
    settings.THROTTLE_ADDRESS_RATE = "2/min"
    c = Client()
    codes = [
        c.get("/api/platform/csrf/", HTTP_HOST="platform.localhost").status_code for _ in range(3)
    ]
    assert codes == [200, 200, 429]


def test_the_daily_state_command_moves_farms_by_the_clock() -> None:
    import datetime
    from io import StringIO

    from django.core.management import call_command
    from django.utils import timezone

    from apps.subscriptions.models import Subscription

    farm = make_farm("F", A)
    Subscription.objects.filter(farm=farm).update(
        trial_ends_at=timezone.now() - datetime.timedelta(days=40)
    )
    out = StringIO()
    call_command("evaluate_subscriptions", stdout=out)
    assert "1 farm(s) changed" in out.getvalue()
    assert Subscription.objects.get(farm=farm).state != "trial"
    again = StringIO()
    call_command("evaluate_subscriptions", stdout=again)
    assert "0 farm(s) changed" in again.getvalue()


def test_create_operator_asks_for_a_password_and_applies_the_password_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from django.core.management import call_command
    from django.core.management.base import CommandError

    from apps.accounts.models import Person

    answers = iter(["short", "short"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(answers))
    with pytest.raises(CommandError):
        call_command("create_operator", "newops")
    assert not Person.objects.filter(login_name="newops").exists()
    answers = iter(["a-long-operator-pass-9", "a-long-operator-pass-9"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(answers))
    call_command("create_operator", "newops")
    person = Person.objects.get(login_name="newops")
    assert person.is_platform and person.check_password("a-long-operator-pass-9")
    answers = iter(["a-long-operator-pass-9", "a-long-operator-pass-9"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(answers))
    with pytest.raises(CommandError, match="already used"):
        call_command("create_operator", "newops")
