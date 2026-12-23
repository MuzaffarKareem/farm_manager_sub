"""The current farm of this request/script, in one place (FR-T4, FR-T8, FR-T19).

Two things must agree: the ``ContextVar`` (layer 1, used by the scoped manager) and the
transaction-local PostgreSQL setting ``app.farm_id`` (layer 2, used by row-level security).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from django.db import connection, transaction

_current_farm_id: ContextVar[int | None] = ContextVar("current_farm_id", default=None)


class NoFarmSet(RuntimeError):
    """Raised when farm data is touched with no farm set. Fails closed."""


def get_farm_id() -> int | None:
    return _current_farm_id.get()


def require_farm_id() -> int:
    farm_id = _current_farm_id.get()
    if farm_id is None:
        raise NoFarmSet("No farm is set. Wrap this code in farm_context(farm).")
    return farm_id


def set_db_farm(farm_id: int | None) -> None:
    """Make the setting INSIDE the current transaction only (``is_local = true``).

    Never a session-level setting: a pooler may give each statement a different connection.
    """
    if not connection.in_atomic_block:
        raise RuntimeError("app.farm_id may only be set inside a transaction")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('app.farm_id', %s, true)",
            ["" if farm_id is None else str(farm_id)],
        )


def _db_farm_id() -> int | None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT NULLIF(current_setting('app.farm_id', true), '')")
        value = cursor.fetchone()[0]
    return int(value) if value else None


@contextmanager
def activated(farm_id: int, *, restore: bool = True) -> Iterator[None]:
    """Set the context var and the database setting. Caller owns the transaction.

    ``restore=False`` (the request middleware) makes ``set_config`` the very first statement:
    the transaction ends with the request, which clears the setting by itself.
    """
    previous_db = _db_farm_id() if restore else None
    set_db_farm(farm_id)
    token = _current_farm_id.set(farm_id)
    failed = False
    try:
        yield
    except BaseException:
        failed = True
        raise
    finally:
        _current_farm_id.reset(token)
        # On an exception the transaction (or savepoint) rolls back, and that restores the
        # setting by itself; running SQL in a possibly aborted transaction would mask the error.
        if restore and not failed and not connection.needs_rollback:
            set_db_farm(previous_db)


@contextmanager
def farm_context(farm: object | int) -> Iterator[None]:
    """For scripts, management commands, jobs and tests (FR-T19).

    Opens its own transaction and refuses to run without a farm.
    """
    farm_id = getattr(farm, "pk", farm)
    if not isinstance(farm_id, int):
        raise NoFarmSet("farm_context() needs a farm or a farm id")
    with transaction.atomic(), activated(farm_id):
        yield
