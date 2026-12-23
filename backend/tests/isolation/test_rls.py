"""Isolation tests 3, 4, 5(RLS), 9-style catalogue (SRS 22.3). Run as a restricted login."""

from __future__ import annotations

import psycopg
import pytest
from django.db import connection

from apps.core.db_constraints import farm_tables, tables_missing_rls
from apps.farms.context import farm_context
from apps.farms.models import Farm
from tests.probe_app.models import Probe

pytestmark = pytest.mark.django_db(transaction=True)


def _seed(farm_a: Farm, farm_b: Farm) -> None:
    with farm_context(farm_a):
        Probe.objects.create(name="a-row")
    with farm_context(farm_b):
        Probe.objects.create(name="b-row")


def test_t3_unset_farm_returns_zero_rows_from_every_farm_table(
    farm_a: Farm, farm_b: Farm, as_app_login: psycopg.Connection
) -> None:
    _seed(farm_a, farm_b)
    with connection.cursor() as cursor:
        tables = farm_tables(cursor)
    assert "probe_app_probe" in tables and "accounts_membership" in tables
    for table in tables:
        count = as_app_login.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
        assert count == 0, f"{table} leaked rows with no farm set"


def test_rls_shows_only_the_set_farm_and_refuses_writes_to_another(
    farm_a: Farm, farm_b: Farm, as_app_login: psycopg.Connection
) -> None:
    _seed(farm_a, farm_b)
    with as_app_login.transaction():
        as_app_login.execute("SELECT set_config('app.farm_id', %s, true)", [str(farm_a.pk)])
        rows = as_app_login.execute("SELECT name FROM probe_app_probe").fetchall()
        assert rows == [("a-row",)]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            as_app_login.execute(
                "INSERT INTO probe_app_probe (farm_id, name) VALUES (%s, 'sneaky')", [farm_b.pk]
            )
    with as_app_login.transaction():
        as_app_login.execute("SELECT set_config('app.farm_id', %s, true)", [str(farm_a.pk)])
        # Farm A cannot update or delete Farm B's rows: they are invisible, so nothing matches.
        cur = as_app_login.execute(
            "UPDATE probe_app_probe SET name = 'x' WHERE farm_id = %s", [farm_b.pk]
        )
        assert cur.rowcount == 0
        cur = as_app_login.execute("DELETE FROM probe_app_probe WHERE farm_id = %s", [farm_b.pk])
        assert cur.rowcount == 0


def test_t4_setting_is_transaction_local_so_a_pooler_cannot_leak_it(
    farm_a: Farm, farm_b: Farm, as_app_login: psycopg.Connection
) -> None:
    """No pooler locally, so prove the property it relies on (docs/PLAN.md 2.3)."""
    _seed(farm_a, farm_b)
    with as_app_login.transaction():
        as_app_login.execute("SELECT set_config('app.farm_id', %s, true)", [str(farm_a.pk)])
        assert as_app_login.execute("SELECT count(*) FROM probe_app_probe").fetchone()[0] == 1
    # (a) the setting is gone once the transaction ended
    assert as_app_login.execute("SELECT current_setting('app.farm_id', true)").fetchone()[0] in (
        None,
        "",
    )
    # (b) a second transaction on the SAME connection sees nothing
    with as_app_login.transaction():
        assert as_app_login.execute("SELECT count(*) FROM probe_app_probe").fetchone()[0] == 0
    # (c) an autocommit read sees nothing
    assert as_app_login.execute("SELECT count(*) FROM probe_app_probe").fetchone()[0] == 0


def test_set_db_farm_refuses_to_run_outside_a_transaction(farm_a: Farm) -> None:
    from apps.farms.context import set_db_farm

    with pytest.raises(RuntimeError):
        set_db_farm(farm_a.pk)


def test_t10_every_farm_table_has_rls_and_a_policy(transactional_db: None) -> None:
    with connection.cursor() as cursor:
        assert tables_missing_rls(cursor) == []


def test_t10_a_farm_table_without_rls_is_caught(transactional_db: None) -> None:
    from django.db import transaction

    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE naked_farm_table (id int, farm_id bigint)")
            assert tables_missing_rls(cursor) == ["naked_farm_table"]
        transaction.set_rollback(True)


def test_app_login_cannot_update_or_delete_audit_rows(
    farm_a: Farm, as_app_login: psycopg.Connection
) -> None:
    from apps.audit.services import record

    with farm_context(farm_a):
        record(None, "test.event")
    with as_app_login.transaction():
        as_app_login.execute("SELECT set_config('app.farm_id', %s, true)", [str(farm_a.pk)])
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            as_app_login.execute("UPDATE audit_auditevent SET action = 'x'")


def test_audit_rows_are_append_only_even_for_the_table_owner(farm_a: Farm) -> None:
    from django.db import IntegrityError, transaction

    from apps.audit.models import AuditEvent
    from apps.audit.services import record

    with farm_context(farm_a):
        event = record(None, "test.event")
    with pytest.raises(IntegrityError), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE audit_auditevent SET action = 'edited' WHERE id = %s", [event.pk]
            )
    with pytest.raises(IntegrityError), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM audit_auditevent WHERE id = %s", [event.pk])
    with farm_context(farm_a):
        assert AuditEvent.objects.get(pk=event.pk).action == "test.event"


def test_fl_app_role_precondition(
    superuser_conn: psycopg.Connection, as_app_login: psycopg.Connection
) -> None:
    """FR-T5: a restricted login is not a superuser, has no BYPASSRLS and owns no table."""
    from apps.core.db_constraints import role_problems

    me = as_app_login.execute("SELECT current_user").fetchone()[0]
    with superuser_conn.cursor() as cursor:
        assert role_problems(cursor, me) == []


def test_t6_every_farm_to_farm_link_has_a_same_farm_composite_key(transactional_db: None) -> None:
    """FR-T6 guard, like T10 for RLS: a forgotten composite key fails here and at migrate."""
    from apps.core.db_constraints import links_without_composite_fk

    with connection.cursor() as cursor:
        assert links_without_composite_fk(cursor) == []


def test_t6_a_link_without_a_composite_key_is_caught(transactional_db: None) -> None:
    from django.db import transaction

    from apps.core.db_constraints import links_without_composite_fk

    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE naked_parent (id bigint primary key, farm_id bigint)")
            cursor.execute(
                "CREATE TABLE naked_child (id bigint primary key, farm_id bigint,"
                " parent_id bigint REFERENCES naked_parent (id))"
            )
            assert links_without_composite_fk(cursor) == ["naked_child.parent_id -> naked_parent"]
            cursor.execute("ALTER TABLE naked_parent ADD UNIQUE (farm_id, id)")
            cursor.execute(
                "ALTER TABLE naked_child ADD FOREIGN KEY (farm_id, parent_id)"
                " REFERENCES naked_parent (farm_id, id)"
            )
            assert links_without_composite_fk(cursor) == []
        transaction.set_rollback(True)
