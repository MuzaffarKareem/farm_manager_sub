"""One transaction per farm request; app.farm_id is its FIRST statement (FR-T8, FR-T13)."""

from __future__ import annotations

import zoneinfo
from collections.abc import Callable

from django.conf import settings
from django.contrib.auth import logout
from django.db import transaction
from django.http import HttpRequest, HttpResponse, HttpResponseNotFound, JsonResponse
from django.utils import timezone

from apps.subscriptions.guards import may_sign_in
from apps.subscriptions.services import current_state as subscription_state

from .context import activated
from .models import Farm, FarmDomain

HEALTH_PATH = "/health/"
# A person whose first password came from the operator may do only this until they change it.
PASSWORD_FIRST_ALLOWED = frozenset(
    {
        "/api/auth/me/",
        "/api/auth/change-password/",
        "/api/auth/logout/",
        "/api/auth/csrf/",
        "/api/auth/farm/",
        "/api/auth/logo/",
    }
)
# An Owner whose plan requires two-step sign-in may do only this until it is on.
TWO_STEP_ALLOWED = PASSWORD_FIRST_ALLOWED | {
    "/api/auth/two-step/",
    "/api/auth/two-step/setup/",
    "/api/auth/two-step/confirm/",
}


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
            if (
                farm is not None
                and getattr(user, "is_platform", False)
                and request.session.get("support_grant_id")
            ):
                return self._support_request(request, farm, user)
            if farm is not None:
                member = Membership.objects.filter(person=user, is_active=True).first()
                valid = (
                    request.session.get("farm_id") == farm.pk
                    and member is not None
                    and may_sign_in(member.role, subscription_state(farm.pk))
                )
            else:
                valid = bool(getattr(user, "is_platform", False))
            if not valid:
                logout(request)
            elif farm is not None and getattr(user, "must_change_password", False):
                if request.path not in PASSWORD_FIRST_ALLOWED:
                    return JsonResponse(
                        {"detail": "Choose a new password first.", "must_change_password": True},
                        status=403,
                    )
            elif farm is not None and member is not None and request.path not in TWO_STEP_ALLOWED:
                from apps.accounts.api.views import twostep_required

                if twostep_required(user, member.role, farm.pk):
                    return JsonResponse(
                        {"detail": "Set up two-step sign-in first.", "two_step_required": True},
                        status=403,
                    )
        return self.get_response(request)

    def _support_request(self, request: HttpRequest, farm: Farm, user: object) -> HttpResponse:
        """An operator inside a support session (SRS 17.7): valid only while the Owner's grant
        is on; every request is written to THIS farm's audit log; nothing but reading is
        allowed."""
        from apps.accounts import support
        from apps.audit import services as audit

        grant = support.grant_is_valid(request.session.get("support_grant_id"), farm.pk)
        if grant is None or request.session.get("farm_id") != farm.pk:
            logout(request)  # the grant ended or ran out: the session is over
            return self.get_response(request)
        request.support_grant = grant  # type: ignore[attr-defined]
        audit.record(
            user,
            "support.request",
            "Request",
            "",
            None,
            {
                "operator": getattr(user, "login_name", ""),
                "method": request.method,
                "path": request.path,
            },
        )
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.path != "/api/auth/logout/":
            return JsonResponse({"detail": "A support session is read-only."}, status=403)
        return self.get_response(request)
