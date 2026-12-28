"""The Owner's branding screen and the public logo (SRS 19.3). One permission: settings.branding."""

from __future__ import annotations

from typing import Any

from django.http import HttpResponse
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import HasPermission
from apps.audit import services as audit
from apps.core.api import body, handled

from . import branding as b
from .models import FarmProfile


class BrandingInput(ValueError):
    pass


def _page(request: Request) -> dict[str, Any]:
    farm = request._request.farm  # type: ignore[attr-defined]
    info = b.branding_of(farm)
    profile = b.profile_of()
    return {
        **info,
        "farm_name": farm.name,
        "display_name": profile.display_name if profile else "",
        "palettes": [
            {"key": k, "label": v["label"], "tokens": {"light": v["light"], "dark": v["dark"]}}
            for k, v in b.PALETTES.items()
        ],
        "logo_max_bytes": b.LOGO_MAX_BYTES,
    }


@api_view(["GET", "PUT"])
@permission_classes([HasPermission("settings.branding", write="settings.branding")])
@handled(b.BrandingError)
def branding(request: Request) -> Response:
    if request.method == "GET":
        return Response(_page(request))
    farm = request._request.farm  # type: ignore[attr-defined]
    d = body(request)
    profile = FarmProfile.objects.select_for_update().get()
    before = {
        "display_name": profile.display_name,
        "palette": profile.palette,
        "currency_label": farm.currency_label,
        "logo": b.fingerprint(bytes(profile.logo) if profile.logo else None),
    }
    if "display_name" in d:
        name = str(d["display_name"] or "").strip()
        if len(name) > 120:
            raise b.BrandingError("The name is at most 120 characters")
        profile.display_name = name
    if "palette" in d:
        if d["palette"] not in b.PALETTES:
            raise b.BrandingError("Choose one of the listed colour schemes")
        profile.palette = str(d["palette"])
    if "currency_label" in d:
        label = str(d["currency_label"] or "").strip()
        if len(label) > 10:
            raise b.BrandingError("The currency label is at most 10 characters")
        if label != farm.currency_label:
            farm.currency_label = label
            farm.save(update_fields=["currency_label"])
    if d.get("remove_logo"):
        profile.logo, profile.logo_type = None, ""
        profile.logo_version += 1
    elif d.get("logo"):
        raw, kind = b.read_logo(d["logo"])
        profile.logo, profile.logo_type = raw, kind
        profile.logo_version += 1
    profile.save()
    after = {
        "display_name": profile.display_name,
        "palette": profile.palette,
        "currency_label": farm.currency_label,
        "logo": b.fingerprint(bytes(profile.logo) if profile.logo else None),
    }
    audit.record(request.user, "branding.update", "FarmProfile", profile.pk, before, after)
    return Response(_page(request))


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def logo(request: Request) -> HttpResponse:
    """The farm's own logo for its sign-in page and print headers. Public by design: it is the
    same picture the farm prints on every document. Only THIS farm's (row-level security)."""
    profile = FarmProfile.objects.first()
    if profile is None or not profile.logo or not profile.logo_type:
        return HttpResponse(status=404)
    response = HttpResponse(bytes(profile.logo), content_type=f"image/{profile.logo_type}")
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, max-age=3600"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response
