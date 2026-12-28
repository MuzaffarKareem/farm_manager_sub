"""``ALLOWED_HOSTS`` that also accepts every farm address in the database.

An own domain approved by the operator (FarmDomain) must be served without a settings change or a
restart. Django checks the Host header against ``settings.ALLOWED_HOSTS`` by iterating it, so this
list yields the fixed entries first and then the known farm hosts. The farm hosts are cached for a
short time and the cache is dropped whenever a FarmDomain changes."""

from __future__ import annotations

import time
from collections.abc import Iterator

_TTL_SECONDS = 30.0
_cache: tuple[float, list[str]] | None = None


def forget() -> None:
    global _cache
    _cache = None


def _farm_hosts() -> list[str]:
    global _cache
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < _TTL_SECONDS:
        return _cache[1]
    try:
        from .models import FarmDomain

        hosts = list(FarmDomain.objects.values_list("host", flat=True))
    except Exception:  # noqa: BLE001 - before the tables exist (first migrate) only the fixed list
        return []
    _cache = (now, hosts)
    return hosts


class DynamicAllowedHosts(list[str]):
    def __iter__(self) -> Iterator[str]:
        yield from super().__iter__()
        yield from _farm_hosts()
