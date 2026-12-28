"""The service's terms and privacy texts, supplied by the operator as plain files (M10)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from django.conf import settings
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response

MAX_BYTES = 50_000
PAGES = {"terms": "terms.txt", "privacy": "privacy.txt"}


def read_pages(folder: Path | None = None) -> dict[str, str | None]:
    base = Path(folder or settings.LEGAL_DIR)
    out: dict[str, str | None] = {}
    for key, name in PAGES.items():
        path = base / name
        try:
            out[key] = (
                path.read_text(encoding="utf-8")
                if path.is_file() and path.stat().st_size <= MAX_BYTES
                else None
            )
        except (OSError, UnicodeDecodeError):
            out[key] = None
    return out


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def legal(request: Request) -> Response:
    """Plain text only; the screen shows it as text, never as markup."""
    data: dict[str, Any] = read_pages()
    return Response(data)
