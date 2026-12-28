"""Go-live checklist and CSV import, on the farm's own address (FR-O3)."""

from __future__ import annotations

import datetime

from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import HasPermission, codes_of
from apps.accounts.features import has_feature
from apps.console import domains
from apps.console.models import DomainRequest
from apps.core.api import body, handled

from . import csv_import, golive

KIND_CODE = {
    "customers": "masters.change",
    "vendors": "purchases.create",
    "purchase_items": "purchases.create",
}


@api_view(["GET"])
@permission_classes([HasPermission("users.manage")])
def go_live(request: Request) -> Response:
    return Response(golive.checklist())


@api_view(["POST"])
@permission_classes([HasPermission("users.manage")])
@handled(golive.GoLiveError)
def go_live_skip(request: Request) -> Response:
    d = body(request)
    return Response(
        golive.set_skipped(request.user, str(d.get("key", "")), bool(d.get("skipped", True)))
    )


def _import(request: Request, *, save: bool) -> Response:
    d = body(request)
    kind = str(d.get("kind", ""))
    if kind not in csv_import.KINDS:
        return Response({"detail": "Choose what to import"}, status=status.HTTP_400_BAD_REQUEST)
    if KIND_CODE[kind] not in codes_of(request):
        return Response(
            {"detail": "You may not import that list"}, status=status.HTTP_403_FORBIDDEN
        )
    opening = parse_date(str(d.get("opening_date") or "")) or datetime.date.today()
    func = csv_import.run if save else csv_import.check
    try:
        result = func(kind, str(d.get("csv", "")), request.user, opening)
    except csv_import.ImportRefused as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(result)


@api_view(["POST"])
@permission_classes([HasPermission("masters.view", write="masters.view")])
@handled(csv_import.ImportRefused)
def import_check(request: Request) -> Response:
    return _import(request, save=False)


@api_view(["POST"])
@permission_classes([HasPermission("masters.view", write="masters.change")])
@handled(csv_import.ImportRefused)
def import_run(request: Request) -> Response:
    return _import(request, save=True)


@api_view(["GET"])
@permission_classes([HasPermission("masters.view")])
def import_samples(request: Request) -> Response:
    return Response(csv_import.SAMPLES)


@api_view(["GET", "POST"])
@permission_classes([HasPermission("settings.branding", write="settings.branding")])
@handled(domains.DomainError)
def own_domain(request: Request) -> Response:
    """The Owner's page for an own domain: only for plans that include it (FR-B3)."""
    farm = request._request.farm  # type: ignore[attr-defined]
    allowed = has_feature(farm.pk, "own_domain")
    if request.method == "POST":
        if not allowed:
            return Response(
                {"detail": "Your plan does not include an own domain"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        domains.request_domain(farm, request.user, body(request).get("host"))
    last = DomainRequest.objects.filter(farm=farm).order_by("-id").first()
    return Response(
        {
            "allowed": allowed,
            "addresses": sorted(farm.domains.values_list("host", flat=True)),
            "request": {"host": last.host, "status": last.status} if last else None,
        }
    )
