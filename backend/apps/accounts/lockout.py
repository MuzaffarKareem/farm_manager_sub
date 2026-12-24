"""Short lock after repeated refusals (FR-U-10; plan decision 5).

Failures are counted per farm username and per address inside one farm (the table is a farm
table, so a lock in Farm A never touches Farm B). A farm username is locked when it has
``SIGNIN_MAX_FAILURES`` failures in the last ``SIGNIN_WINDOW_MINUTES``; an address likewise. The
lock lifts by itself as the failures age out. While locked the password is not even checked and
the answer is the SAME as for a wrong password, so nobody learns whether a name exists. The
moment a lock starts it is written to the farm's audit log. Names that do not exist are counted
too, for the same reason.
"""

from __future__ import annotations

import datetime
from typing import Any

from django.conf import settings
from django.utils import timezone

from apps.audit import services as audit

from .models import SignInFailure

SIGNIN = "signin"
JOIN = "join"  # invitation codes (join page and "Join another farm")


def _cutoff() -> datetime.datetime:
    return timezone.now() - datetime.timedelta(minutes=settings.SIGNIN_WINDOW_MINUTES)


def _name(raw: Any) -> str:
    return str(raw or "").strip().lower()[:50]


def _count(kind: str, *, username: str = "", address: str = "") -> int:
    rows = SignInFailure.objects.filter(kind=kind, at__gte=_cutoff())
    if username:
        return rows.filter(username=username).count()
    return rows.filter(address=address).count() if address else 0


def is_locked(kind: str, username: Any, address: str) -> bool:
    limit = settings.SIGNIN_MAX_FAILURES
    name = _name(username)
    return bool(
        (name and _count(kind, username=name) >= limit)
        or (address and _count(kind, address=address) >= limit)
    )


def record_failure(kind: str, username: Any, address: str) -> None:
    """Count one refusal, drop rows too old to matter, and audit the start of a lock."""
    name = _name(username)
    SignInFailure.objects.filter(at__lt=_cutoff()).delete()
    SignInFailure.objects.create(kind=kind, username=name, address=address[:45])
    limit = settings.SIGNIN_MAX_FAILURES
    for by, count in (
        ("username", _count(kind, username=name) if name else 0),
        ("address", _count(kind, address=address) if address else 0),
    ):
        if count == limit:  # exactly when the lock starts, once
            audit.record(
                None,
                "signin.lockout" if kind == SIGNIN else "invitation.lockout",
                "SignInFailure",
                "",
                None,
                {"by": by, "farm_username": name, "address": address, "failures": count},
            )


def clear(kind: str, username: Any) -> None:
    """A good sign-in forgets that name's earlier failures (the address keeps its count)."""
    name = _name(username)
    if name:
        SignInFailure.objects.filter(kind=kind, username=name).delete()
