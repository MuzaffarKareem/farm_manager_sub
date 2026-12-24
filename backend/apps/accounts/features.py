"""Plan-gated features (FR-U-13). Until plans exist (M8) every farm has every feature; M8 swaps
the body of ``has_feature`` for the real plan check and nothing else changes."""

from __future__ import annotations

from typing import Any


def has_feature(farm: Any, feature: str) -> bool:
    return True
