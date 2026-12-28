"""The Owner's "Export my data" (SRS 19.5). Works in every subscription state: it is a read."""

from __future__ import annotations

from django.http import HttpResponse
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request

from apps.accounts.api.permissions import HasPermission
from apps.audit import services as audit

from .branding import brand_name
from .export import build_export


@api_view(["GET"])
@permission_classes([HasPermission("data.export")])
def export_data(request: Request) -> HttpResponse:
    farm = request._request.farm  # type: ignore[attr-defined]
    now = timezone.now()
    content, summary = build_export(brand_name(farm), today=timezone.localdate(), now=now)
    audit.record(
        request.user,
        "export.created",
        "Farm",
        farm.pk,
        None,
        {
            "tables": len(summary["tables"]),
            "rows": sum(summary["tables"].values()),
            "balanced": summary["balanced"],
        },
    )
    response = HttpResponse(content, content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="farm-data-{now:%Y%m%d}.zip"'
    response["Cache-Control"] = "no-store"
    return response
