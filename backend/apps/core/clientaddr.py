"""The caller's address for the sign-in locks, with an optional trusted proxy (SRS 17, M9 plan 11).

``TRUSTED_PROXY_COUNT`` = 0 (default): the web server's ``REMOTE_ADDR`` only, as before.
``TRUSTED_PROXY_COUNT`` = N: N proxies we run sit in front. Each appends the address it saw to
``X-Forwarded-For``, so the Nth address from the RIGHT is the real caller. Anything a caller
puts on the left of that is ignored, so forged headers cannot choose the address. If the header
has fewer than N entries (a request that skipped the proxy) we fall back to ``REMOTE_ADDR``."""

from __future__ import annotations

import ipaddress
from typing import Any

from django.conf import settings


def _valid(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def client_address(request: Any) -> str:
    remote = str(request.META.get("REMOTE_ADDR", ""))[:45]
    count = int(getattr(settings, "TRUSTED_PROXY_COUNT", 0) or 0)
    if count <= 0:
        return remote
    parts = [p for p in str(request.META.get("HTTP_X_FORWARDED_FOR", "")).split(",") if p.strip()]
    if len(parts) < count:
        return remote
    return _valid(parts[-count]) or remote
