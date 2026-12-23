from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from .models import IdempotencyKey


def claim(user: Any, key: str, request_hash: str) -> tuple[IdempotencyKey, bool]:
    """Return (record, created). ``created`` False means this is a retry: replay the saved answer.

    The key is unique per farm and user, so the same key in two farms never collides.
    """
    try:
        with transaction.atomic():
            return IdempotencyKey.objects.create(
                user=user, key=key, request_hash=request_hash
            ), True
    except IntegrityError:
        return IdempotencyKey.objects.get(user=user, key=key), False
