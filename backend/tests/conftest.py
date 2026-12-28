from __future__ import annotations

import secrets
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from django.db import connection
from psycopg import sql

from apps.accounts.models import Membership, Person
from apps.core.db_constraints import grant_app_privileges
from apps.core.db_roles import MissingSuperuser, superuser_connect
from apps.farms.context import farm_context
from apps.farms.models import Farm, FarmDomain


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]):  # type: ignore[no-untyped-def]
    """FR-T21: a skipped isolation test counts as a FAILED test."""
    outcome = yield
    report = outcome.get_result()
    if "isolation" in item.nodeid and report.skipped:
        report.outcome = "failed"
        report.longrepr = "Isolation tests must never be skipped (FR-T21)."


def make_farm(name: str, host: str, tz: str = "UTC") -> Farm:
    farm = Farm.objects.create(name=name, time_zone=tz)
    FarmDomain.objects.create(farm=farm, host=host)
    return farm


@pytest.fixture
def farm_a(transactional_db: None) -> Farm:
    return make_farm("Farm A", "farm-a.localhost")


@pytest.fixture
def farm_b(transactional_db: None) -> Farm:
    return make_farm("Farm B", "farm-b.localhost", tz="Asia/Karachi")


def make_member(
    farm: Farm, username: str, password: str = "correct-horse-1", role: str = "admin"
) -> Person:
    person = Person.objects.create_person(password=password)
    with farm_context(farm):
        Membership.objects.create(person=person, role=role, farm_username=username)
    return person


@pytest.fixture
def superuser_conn() -> Iterator[psycopg.Connection]:
    """Superuser connection to the cluster. A missing password FAILS, never skips (FR-T21)."""
    try:
        conn = superuser_connect(connection.settings_dict["NAME"])
    except MissingSuperuser as exc:
        pytest.fail(str(exc))
    with conn:
        yield conn


@pytest.fixture
def as_app_login(
    transactional_db: None, superuser_conn: psycopg.Connection
) -> Iterator[psycopg.Connection]:
    """A connection logged in as a throwaway role with fl_app's rights (not owner, no BYPASSRLS).

    Autocommit, so every statement is its own transaction unless the test opens one.
    """
    role = f"fl_test_{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(16)
    dbname = connection.settings_dict["NAME"]
    superuser_conn.execute(
        sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}").format(
            sql.Identifier(role), sql.Literal(password)
        )
    )
    superuser_conn.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
            sql.Identifier(dbname), sql.Identifier(role)
        )
    )
    with superuser_conn.cursor() as cursor:
        grant_app_privileges(cursor, role)
    db = connection.settings_dict
    conn = psycopg.connect(
        host=db["HOST"],
        port=db["PORT"],
        user=role,
        password=password,
        dbname=dbname,
        autocommit=True,
    )
    try:
        yield conn
    finally:
        conn.close()
        superuser_conn.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
        superuser_conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


@pytest.fixture
def restricted_login(transactional_db: None, superuser_conn: psycopg.Connection) -> Iterator[str]:
    """Run Django ITSELF as a restricted login (not owner, no BYPASSRLS) for one test (FR-T21).

    The whole request path (middleware, set_config, sign-in, sessions, numbering) then runs with
    row-level security applied. Teardown restores the owner so the table flush can TRUNCATE.
    Threads build their connections from the same settings dict, so they are restricted too.
    """
    role = f"fl_test_{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(16)
    settings_dict = connection.settings_dict
    dbname = settings_dict["NAME"]
    owner_user, owner_password = settings_dict["USER"], settings_dict["PASSWORD"]
    superuser_conn.execute(
        sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}").format(
            sql.Identifier(role), sql.Literal(password)
        )
    )
    superuser_conn.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
            sql.Identifier(dbname), sql.Identifier(role)
        )
    )
    with superuser_conn.cursor() as cursor:
        grant_app_privileges(cursor, role)
    connection.close()
    settings_dict["USER"], settings_dict["PASSWORD"] = role, password
    try:
        yield role
    finally:
        connection.close()
        settings_dict["USER"], settings_dict["PASSWORD"] = owner_user, owner_password
        superuser_conn.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
        superuser_conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


@pytest.fixture(autouse=True)
def generous_plans(monkeypatch: pytest.MonkeyPatch) -> None:
    """The suites of M1 to M7 build farms with many people, custom roles and purchases on the
    default Trial. Give THAT plan room, so they keep testing what they test. The subscription
    tests (tests/subscriptions) override this fixture and use the SRS numbers as they are."""
    from apps.subscriptions import services as subscriptions

    real = subscriptions.ensure_default_plans

    def generous() -> None:
        real()
        from apps.subscriptions.models import Plan, PlanFeature

        Plan.objects.filter(code="trial").update(max_people=60)
        PlanFeature.objects.filter(plan__code="trial", key="custom_roles").update(value="on")

    monkeypatch.setattr(subscriptions, "ensure_default_plans", generous)


@pytest.fixture(autouse=True)
def dynamic_allowed_hosts(settings: Any) -> None:
    """Django's test setup replaces ALLOWED_HOSTS with a plain list; put the real class back so
    approved own domains behave in tests as they do in production."""
    from apps.farms.hosts import DynamicAllowedHosts, forget

    settings.ALLOWED_HOSTS = DynamicAllowedHosts(list(settings.ALLOWED_HOSTS))
    forget()


@pytest.fixture(autouse=True)
def clear_throttle_cache() -> None:
    from django.core.cache import cache

    cache.clear()
