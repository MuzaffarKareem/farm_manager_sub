"""Farm addresses (SRS 19.4, FR-O2): one subdomain label on the operator's own domain."""

from __future__ import annotations

import re

from django.conf import settings

# Names the platform itself, or a visitor, could mistake for something official.
RESERVED = frozenset(
    {
        "www", "api", "admin", "platform", "app", "static", "mail", "support", "help",
        "billing", "console", "root", "localhost", "ftp", "smtp", "imap", "pop", "ns1", "ns2",
        "status", "docs", "blog", "login", "signin", "dashboard", "cdn", "assets", "test",
    }
)  # fmt: skip
_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,38})[a-z0-9]$")


class AddressError(ValueError):
    """The address cannot be used; the message says why."""


def clean_label(raw: object) -> str:
    label = str(raw or "").strip().lower()
    if not _LABEL.match(label):
        raise AddressError(
            "The address is 3 to 40 letters, numbers or dashes, and cannot start or end with a dash"
        )
    if "--" in label:
        raise AddressError("The address cannot have two dashes in a row")
    if label in RESERVED or label in _platform_labels():
        raise AddressError("That address is reserved")
    return label


def _platform_labels() -> set[str]:
    return {host.split(".")[0] for host in settings.PLATFORM_HOSTS}


def host_for(label: str) -> str:
    return f"{label}.{settings.FARM_DOMAIN_SUFFIX}".lower()
