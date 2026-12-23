"""Starter expense heads (FR-E1). Changing this list needs a data migration (FR-L1)."""

from __future__ import annotations

STARTER_HEADS = [
    "Feed",
    "Medicine & Vaccines",
    "Labour & Salaries",
    "Transport",
    "Utilities",
    "Repairs & Maintenance",
]


def apply_starter() -> None:
    from .services import ensure_head

    for name in STARTER_HEADS:
        ensure_head(name)
