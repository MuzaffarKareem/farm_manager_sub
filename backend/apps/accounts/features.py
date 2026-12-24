"""Plan-gated features (FR-U-13, SRS 18.1). The plan's feature rows decide; nothing is hard
coded. A farm with no subscription has no features (fails closed)."""

from __future__ import annotations

from typing import Any

from django.db.models import QuerySet

from apps.subscriptions.models import PlanFeature, Subscription

OFF = "off"
KEYS = ("purchases", "custom_roles", "own_domain", "export", "two_step")


def _farm_id(farm: Any) -> int:
    return farm if isinstance(farm, int) else int(farm.pk)


def _plan_ids(farm: Any) -> QuerySet[Subscription]:
    return Subscription.objects.filter(farm_id=_farm_id(farm)).values("plan_id")  # type: ignore[return-value]


def feature_value(farm: Any, feature: str) -> str | None:
    """``on``, ``off``, ``optional`` or ``required_owner``; ``None`` if the farm has no plan."""
    return (
        PlanFeature.objects.filter(plan_id__in=_plan_ids(farm), key=feature)
        .values_list("value", flat=True)
        .first()
    )


def has_feature(farm: Any, feature: str) -> bool:
    value = feature_value(farm, feature)
    return value is not None and value != OFF


def features_of(farm: Any) -> dict[str, str]:
    rows = PlanFeature.objects.filter(plan_id__in=_plan_ids(farm))
    return {key: value for key, value in rows.values_list("key", "value")}
