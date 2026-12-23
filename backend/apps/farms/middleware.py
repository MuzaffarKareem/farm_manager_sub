"""One transaction per farm request; app.farm_id is its FIRST statement (FR-T8, FR-T13)."""

from __future__ import annotations

import zoneinfo
from collections.abc import Callable

from django.conf import settings
from django.contrib.auth import logout
from django.db import transaction
from django.http import HttpRequest, HttpResponse, HttpResponseNotFound
from django.utils import timezone

from .context import activated
from .models import Farm, FarmDomain

HEALTH_PATH = "/health/"


def _not_found() -> HttpResponse:
    # Same neutral page for every unknown address and every other-farm record (FR-T12).
    return HttpResponseNotFound("Not found", content_type="text/plain")


class FarmMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        host = request.get_host().split(":")[0].lower()
        request.farm = None  # type: ignore[attr-defined]

        if host in settings.PLATFORM_HOSTS:
            request.urlconf = "config.urls_platform"
            return self.get_response(request)

        farm = self._farm_for_host(host)
        if farm is None:
            if request.path == HEALTH_PATH:  # health check needs no farm
                request.urlconf = "config.urls_platform"
                return self.get_response(request)
            return _not_found()

        request.urlconf = "config.urls_farm"
        request.farm = farm  # type: ignore[attr-defined]
        with transaction.atomic():
            with activated(
                farm.pk, restore=False
            ):  # first statement: set_config('app.farm_id', ..., true)
                try:
                    tz = zoneinfo.ZoneInfo(farm.time_zone)
                except zoneinfo.ZoneInfoNotFoundError:
                    tz = zoneinfo.ZoneInfo("UTC")
                timezone.activate(tz)
                try:
                    response = self.get_response(request)
                finally:
                    timezone.deactivate()
            if response.status_code >= 500:
                transaction.set_rollback(True)
        return response

    def process_exception(self, request: HttpRequest, exception: Exception) -> None:
        # Django turns exceptions into 500 pages inside get_response, so the atomic block
        # would otherwise commit. Mark it for rollback.
        if getattr(request, "farm", None) is not None:
            transaction.set_rollback(True)

    @staticmethod
    def _farm_for_host(host: str) -> Farm | None:
        # FarmDomain / Farm are platform tables: readable before any farm is set.
        domain = FarmDomain.objects.select_related("farm").filter(host=host).first()
        # Suspended and cancelled farms still resolve: they stay readable (M8 adds the guards).
        return domain.farm if domain is not None else None


class FarmSessionMiddleware:
    """After authentication: the session must belong to this farm (FR-T10)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        from apps.accounts.models import Membership

        farm = getattr(request, "farm", None)
        user = request.user
        if user.is_authenticated:
            if farm is not None:
                valid = (
                    request.session.get("farm_id") == farm.pk
                    and Membership.objects.filter(person=user, is_active=True).exists()
                )
            else:
                valid = bool(getattr(user, "is_platform", False))
            if not valid:
                logout(request)
        return self.get_response(request)
