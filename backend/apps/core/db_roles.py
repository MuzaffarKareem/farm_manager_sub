"""Database roles and the superuser-only helpers (FR-T5, FR-T21).

Superuser credentials come from the environment (``PG_SUPERUSER`` / ``PG_SUPERUSER_PASSWORD``)
and are used ONLY here and by the isolation-test fixtures.
"""

from __future__ import annotations

import os

import psycopg
from django.conf import settings
from psycopg import sql

from config.settings.base import env

from .db_constraints import grant_app_privileges, role_problems


class MissingSuperuser(RuntimeError):
    pass


def superuser_connect(dbname: str = "postgres") -> psycopg.Connection:
    password = os.environ.get("PG_SUPERUSER_PASSWORD") or env("PG_SUPERUSER_PASSWORD", default="")
    if not password:
        raise MissingSuperuser(
            "PG_SUPERUSER_PASSWORD is not set. Put it in backend/.env (never in git or chat)."
        )
    db = settings.DATABASES["default"]
    return psycopg.connect(
        host=db["HOST"],
        port=db["PORT"],
        user=os.environ.get("PG_SUPERUSER") or env("PG_SUPERUSER", default="postgres"),
        password=password,
        dbname=dbname,
        autocommit=True,
    )


def ensure_role(
    conn: psycopg.Connection, role: str, password: str, *, createdb: bool = False
) -> None:
    """Create or update a NOSUPERUSER, NOBYPASSRLS login role."""
    opts = "LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE " + (
        "CREATEDB" if createdb else "NOCREATEDB"
    )
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [role]).fetchone()
    verb = "ALTER" if exists else "CREATE"
    conn.execute(
        sql.SQL("{} ROLE {} WITH {} PASSWORD {}").format(
            sql.SQL(verb), sql.Identifier(role), sql.SQL(opts), sql.Literal(password)
        )
    )


def setup_roles_and_database(owner_password: str, app_password: str) -> list[str]:
    """Create fl_owner, fl_app and the database; grant rights; return any problems found."""
    db = settings.DATABASES["default"]
    owner, app, dbname = settings.DB_OWNER_ROLE, settings.DB_APP_ROLE, db["NAME"]
    with superuser_connect("postgres") as conn:
        ensure_role(conn, owner, owner_password, createdb=True)
        ensure_role(conn, app, app_password)
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", [dbname]).fetchone():
            conn.execute(
                sql.SQL("CREATE DATABASE {} OWNER {}").format(
                    sql.Identifier(dbname), sql.Identifier(owner)
                )
            )
        conn.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(dbname), sql.Identifier(app)
            )
        )
    return apply_grants_and_verify(dbname)


def apply_grants_and_verify(dbname: str) -> list[str]:
    """Run after every migrate: grants for fl_app, then the FR-T5 role precondition."""
    app = settings.DB_APP_ROLE
    with superuser_connect(dbname) as conn, conn.cursor() as cursor:
        grant_app_privileges(cursor, app)
        return role_problems(cursor, app)
