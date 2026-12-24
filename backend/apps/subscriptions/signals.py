from __future__ import annotations

from typing import Any

from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.farms.models import Farm


@receiver(post_save, sender=Farm)
def start_trial_for_new_farm(
    sender: Any, instance: Farm, created: bool, raw: bool, **_: Any
) -> None:
    """No farm exists without a subscription (plan decision 6): a Trial, same transaction."""
    if created and not raw:
        from . import services

        services.start_trial(instance)
