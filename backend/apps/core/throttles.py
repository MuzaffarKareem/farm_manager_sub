"""Request throttling (M10): a ceiling per signed-in person and per address, read from settings at
call time so a test or a deployment can change it. Sign-in has its own, stricter lock
(``apps/accounts/lockout.py``); this stops a runaway client or a scripted flood.

The counters live in Django's cache. The default per-process cache is right for one worker; with
several workers set ``CACHE_URL`` to a shared cache (see docs/DEPLOYMENT.md), or each worker counts
alone and the real ceiling is the rate times the number of workers."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from rest_framework.request import Request
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle

from .clientaddr import client_address


class _Mixin:
    def get_ident(self, request: Request) -> str:
        return client_address(request._request)


class SignedInThrottle(_Mixin, UserRateThrottle):
    scope = "user"

    def get_rate(self) -> str | None:
        return str(settings.THROTTLE_USER_RATE) or None

    def allow_request(self, request: Request, view: Any) -> bool:
        if not (request.user and request.user.is_authenticated):
            return True  # the address-level throttle below handles everyone else
        return super().allow_request(request, view)  # type: ignore[misc, no-any-return]


class AddressThrottle(_Mixin, AnonRateThrottle):
    """Every request, signed in or not, counted per address with a higher ceiling."""

    scope = "address"

    def get_rate(self) -> str | None:
        return str(settings.THROTTLE_ADDRESS_RATE) or None

    def get_cache_key(self, request: Request, view: Any) -> str | None:
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}
