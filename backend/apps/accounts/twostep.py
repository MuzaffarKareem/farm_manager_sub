"""Two-step sign-in with an authenticator app (SRS FR-U-11, D7). Time codes (TOTP, 6 digits, 30 s,
one step of drift allowed) or one of eight single-use backup codes."""

from __future__ import annotations

import hashlib
import secrets
from typing import Any

import pyotp
from django.db import transaction
from django.utils import timezone

from .models import Person, TwoStep

BACKUP_COUNT = 8
ISSUER = (
    "Sign-in"  # the app shows this next to the account; the farm's own name is added by the caller
)


class TwoStepError(Exception):
    pass


def _hash(code: str) -> str:
    return hashlib.sha256(code.replace("-", "").strip().lower().encode()).hexdigest()


def is_enabled(person: Person) -> bool:
    return TwoStep.objects.filter(person=person, confirmed_at__isnull=False).exists()


def begin_setup(person: Person, account: str, issuer: str) -> dict[str, str]:
    """A new secret (replaces an unfinished one). Nothing is required until it is confirmed."""
    if is_enabled(person):
        raise TwoStepError("Two-step sign-in is already on. Turn it off first to set it up again.")
    secret = pyotp.random_base32()
    TwoStep.objects.update_or_create(
        person=person, defaults={"secret": secret, "confirmed_at": None, "backup_hashes": []}
    )
    uri = pyotp.TOTP(secret).provisioning_uri(name=account, issuer_name=issuer[:60] or ISSUER)
    return {"secret": secret, "uri": uri}


def _check_totp(row: TwoStep, code: str) -> bool:
    if not (code.isdigit() and len(code) == 6):
        return False
    totp = pyotp.TOTP(row.secret)
    now = timezone.now().timestamp()
    for drift in (0, -1, 1):
        at = now + drift * 30
        if secrets.compare_digest(totp.at(at), code):
            step = int(at // 30)
            if step <= row.last_step:  # the same code (or an older one) is never accepted twice
                return False
            row.last_step = step
            row.save(update_fields=["last_step"])
            return True
    return False


@transaction.atomic
def verify(person: Person, code: Any) -> bool:
    """True if ``code`` is a current time code or an unused backup code (which is then used up)."""
    row = (
        TwoStep.objects.select_for_update()
        .filter(person=person, confirmed_at__isnull=False)
        .first()
    )
    text = str(code or "").replace(" ", "").strip()
    if row is None or not text:
        return False
    if _check_totp(row, text):
        return True
    digest = _hash(text)
    if digest in row.backup_hashes:
        row.backup_hashes = [h for h in row.backup_hashes if h != digest]
        row.save(update_fields=["backup_hashes"])
        return True
    return False


@transaction.atomic
def confirm_setup(person: Person, code: Any) -> list[str]:
    """The first valid code switches it on; returns the backup codes, shown once."""
    row = TwoStep.objects.select_for_update().filter(person=person).first()
    if row is None or row.confirmed_at is not None:
        raise TwoStepError("Start the set-up first.")
    if not _check_totp(row, str(code or "").replace(" ", "").strip()):
        raise TwoStepError("That code is not right. Check the clock on your phone and try again.")
    codes = [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(BACKUP_COUNT)]
    row.backup_hashes = [_hash(c) for c in codes]
    row.confirmed_at = timezone.now()
    row.save(update_fields=["backup_hashes", "confirmed_at"])
    return codes


@transaction.atomic
def disable(person: Person, password: Any, code: Any) -> None:
    """Needs the password and a valid code, so a stolen session alone cannot switch it off."""
    if not person.check_password(str(password or "")) or not verify(person, code):
        raise TwoStepError("Password or code is not right.")
    TwoStep.objects.filter(person=person).delete()


def remaining_backup_codes(person: Person) -> int:
    row = TwoStep.objects.filter(person=person, confirmed_at__isnull=False).first()
    return len(row.backup_hashes) if row else 0
