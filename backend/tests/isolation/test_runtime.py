"""The running application is restricted; settings and time zone behave (FR-T5, FR-T16, rule 21)."""

from __future__ import annotations

import importlib

import psycopg
import pytest
from django.db import connection
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory
from django.utils import timezone

from apps.core.db_constraints import role_problems
from apps.farms.middleware import FarmMiddleware
from apps.farms.models import Farm

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]


def test_runtime_settings_log_in_as_the_restricted_app_role() -> None:
    """FR-T5: the served application never connects as the table owner."""
    base = importlib.import_module("config.settings.base")
    assert base.DATABASES["default"]["USER"] == base.DB_APP_ROLE == "fl_app"
    assert base.DB_APP_ROLE != base.DB_OWNER_ROLE


def test_restricted_login_fixture_really_is_restricted(superuser_conn: psycopg.Connection) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_user")
        user = cursor.fetchone()[0]
    assert user.startswith("fl_test_")
    with superuser_conn.cursor() as cursor:
        assert role_problems(cursor, user) == []


def test_isolation_level_is_read_committed() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_isolation")
        assert cursor.fetchone()[0] == "read committed"


def test_farm_time_zone_is_active_during_its_request(farm_a: Farm, farm_b: Farm) -> None:
    seen: dict[str, str] = {}

    def view(request: HttpRequest) -> HttpResponse:
        seen["tz"] = str(timezone.get_current_timezone())
        return HttpResponse("ok")

    FarmMiddleware(view)(RequestFactory().get("/x", HTTP_HOST="farm-b.localhost"))
    assert seen["tz"] == "Asia/Karachi"
    FarmMiddleware(view)(RequestFactory().get("/x", HTTP_HOST="farm-a.localhost"))
    assert seen["tz"] == "UTC"
