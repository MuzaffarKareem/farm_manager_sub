"""Operator sign-in lock: five refusals in 15 minutes lock a login name and an address."""

from __future__ import annotations

import datetime

from django.conf import settings
from django.utils import timezone

from apps.subscriptions.services import platform_audit

from .models import PlatformSignInFailure


def _since() -> datetime.datetime:
    return timezone.now() - datetime.timedelta(minutes=settings.SIGNIN_WINDOW_MINUTES)


def is_locked(login_name: str, address: str) -> bool:
    limit = settings.SIGNIN_MAX_FAILURES
    rows = PlatformSignInFailure.objects.filter(at__gte=_since())
    return (bool(login_name) and rows.filter(login_name=login_name).count() >= limit) or (
        bool(address) and rows.filter(address=address).count() >= limit
    )


def record_failure(login_name: str, address: str) -> None:
    """Count a refusal; write ONE audit line the moment a lock starts."""
    was_locked = is_locked(login_name, address)
    PlatformSignInFailure.objects.create(login_name=login_name[:64], address=address)
    if not was_locked and is_locked(login_name, address):
        platform_audit(None, "operator.lockout", None, after={"login_name": login_name[:64]})


def clear(login_name: str) -> None:
    PlatformSignInFailure.objects.filter(login_name=login_name).delete()
