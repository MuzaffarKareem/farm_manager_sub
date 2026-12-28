"""Branding: the farm's own name, logo, palette and currency label (SRS 19.3, FR-BR1..BR4).

Six tested palettes, no free colour pickers. ``contrast`` is the WCAG ratio; the test suite holds
every text pair of every palette, light and dark, to at least 4.5:1."""

from __future__ import annotations

import base64
import binascii
import hashlib
from typing import Any

from .models import Farm, FarmProfile

LOGO_MAX_BYTES = 200 * 1024
PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"

# accent = button/active colour, on = text on it, strong = link/heading accent on the page surface,
# soft = tinted background that strong text may sit on.
PALETTES: dict[str, dict[str, Any]] = {
    "green": {
        "label": "Green",
        "light": {"accent": "#16794a", "on": "#ffffff", "strong": "#0f5f3a", "soft": "#e9f6ef"},
        "dark": {"accent": "#4cc38a", "on": "#05160d", "strong": "#7ad9ac", "soft": "#16291f"},
    },
    "blue": {
        "label": "Blue",
        "light": {"accent": "#1d5fd1", "on": "#ffffff", "strong": "#1747a0", "soft": "#eaf1fd"},
        "dark": {"accent": "#6ea8ff", "on": "#04122b", "strong": "#9cc2ff", "soft": "#15223a"},
    },
    "teal": {
        "label": "Teal",
        "light": {"accent": "#0f766e", "on": "#ffffff", "strong": "#115e59", "soft": "#e6f6f4"},
        "dark": {"accent": "#2dd4bf", "on": "#04201d", "strong": "#5eead4", "soft": "#12302d"},
    },
    "clay": {
        "label": "Clay",
        "light": {"accent": "#b45309", "on": "#ffffff", "strong": "#8a3f06", "soft": "#fdf1e3"},
        "dark": {"accent": "#f59e0b", "on": "#1f1300", "strong": "#fbbf24", "soft": "#33240f"},
    },
    "purple": {
        "label": "Purple",
        "light": {"accent": "#6d28d9", "on": "#ffffff", "strong": "#5b21b6", "soft": "#f1ebfd"},
        "dark": {"accent": "#a78bfa", "on": "#12082b", "strong": "#c4b5fd", "soft": "#241a3d"},
    },
    "slate": {
        "label": "Slate",
        "light": {"accent": "#334155", "on": "#ffffff", "strong": "#1e293b", "soft": "#eef1f5"},
        "dark": {"accent": "#94a3b8", "on": "#0b1220", "strong": "#cbd5e1", "soft": "#1e2530"},
    },
}
DEFAULT_PALETTE = "green"
SURFACE = {"light": "#ffffff", "dark": "#141a22"}  # the page surface text sits on (styles.css)


class BrandingError(ValueError):
    """The Owner's entry was refused; the message says why."""


def _lum(hex_colour: str) -> float:
    rgb = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def palette_tokens(key: str) -> dict[str, Any]:
    chosen = PALETTES.get(key) or PALETTES[DEFAULT_PALETTE]
    return {"light": dict(chosen["light"]), "dark": dict(chosen["dark"])}


def profile_of() -> FarmProfile | None:
    """The current farm's profile, without loading the logo bytes."""
    return FarmProfile.objects.defer("logo").first()


def brand_name(farm: Farm, profile: FarmProfile | None = None) -> str:
    profile = profile if profile is not None else profile_of()
    return (profile.display_name.strip() if profile else "") or farm.name


def branding_of(farm: Farm) -> dict[str, Any]:
    """Everything a screen needs to look like this farm: sent to the sign-in page and by /me."""
    profile = profile_of()
    key = profile.palette if profile and profile.palette in PALETTES else DEFAULT_PALETTE
    has_logo = bool(profile and profile.logo_type)
    return {
        "name": brand_name(farm, profile),
        "currency_label": farm.currency_label,
        "palette": key,
        "tokens": palette_tokens(key),
        "logo": f"/api/auth/logo/?v={profile.logo_version}" if has_logo and profile else None,
    }


def read_logo(data: Any) -> tuple[bytes, str]:
    """Decode and check an uploaded logo: base64 text, PNG or JPEG by its first bytes, <= 200 KB."""
    if not isinstance(data, str) or not data:
        raise BrandingError("Choose a logo file")
    if "," in data[:80] and data.startswith("data:"):  # a data URL from a browser
        data = data.split(",", 1)[1]
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise BrandingError("The logo could not be read") from exc
    if len(raw) > LOGO_MAX_BYTES:
        raise BrandingError("The logo is larger than 200 KB; make it smaller")
    if raw.startswith(PNG):
        return raw, "png"
    if raw.startswith(JPEG):
        return raw, "jpeg"
    raise BrandingError("The logo must be a PNG or JPEG picture")


def fingerprint(raw: bytes | None) -> str:
    return hashlib.sha256(raw).hexdigest()[:12] if raw else ""
