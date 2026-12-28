"""Own domain (plans with ``own_domain``): the Owner asks, the operator checks DNS and approves."""

from __future__ import annotations

import re
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.farms.models import Farm, FarmDomain
from apps.subscriptions import services as s

from .models import DomainRequest

_HOST = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")


class DomainError(s.SubscriptionError):
    pass


def clean_host(raw: Any) -> str:
    host = str(raw or "").strip().lower().rstrip(".")
    if not _HOST.match(host):
        raise DomainError(
            "Enter a web address like eggs.example.com (letters, numbers, dashes, dots)"
        )
    suffix = str(settings.FARM_DOMAIN_SUFFIX).lower()
    if host == suffix or host.endswith("." + suffix):
        raise DomainError("That address already belongs to the platform; choose your own domain")
    if host in {h.lower() for h in settings.PLATFORM_HOSTS}:
        raise DomainError("That address is reserved")
    return host


def request_domain(farm: Farm, actor: Any, raw: Any) -> DomainRequest:
    host = clean_host(raw)
    if (
        FarmDomain.objects.filter(host=host).exists()
        or DomainRequest.objects.filter(host=host, status=DomainRequest.PENDING).exists()
    ):
        raise DomainError("That address is already in use or requested")
    try:
        with transaction.atomic():
            req = DomainRequest.objects.create(farm=farm, host=host, requested_by=actor)
    except IntegrityError as exc:
        raise DomainError(
            "You already have a request waiting; wait for it or ask us to cancel"
        ) from exc
    s.platform_audit(actor, "domain.requested", farm, after={"host": host})
    return req


@transaction.atomic
def decide(req: DomainRequest, actor: Any, *, approve: bool) -> DomainRequest:
    locked = DomainRequest.objects.select_for_update().get(pk=req.pk)
    if locked.status != DomainRequest.PENDING:
        raise DomainError("That request was already decided")
    if approve:
        try:
            with transaction.atomic():
                FarmDomain.objects.create(farm=locked.farm, host=locked.host)
        except IntegrityError as exc:
            raise DomainError("That address is already in use by a farm") from exc
    locked.status = DomainRequest.APPROVED if approve else DomainRequest.REJECTED
    locked.decided_at = timezone.now()
    locked.save(update_fields=["status", "decided_at"])
    s.platform_audit(
        actor,
        "domain.approved" if approve else "domain.rejected",
        locked.farm,
        after={"host": locked.host},
    )
    return locked
