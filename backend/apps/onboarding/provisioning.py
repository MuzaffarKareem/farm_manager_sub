"""``provision_farm()``: a new farm in ONE transaction (SRS 19.2, FR-O1). All or nothing."""

from __future__ import annotations

import secrets
import zoneinfo
from dataclasses import dataclass
from typing import Any

from django.db import IntegrityError, transaction

from apps.accounts.models import Membership, Person
from apps.accounts.services import UserError, check_new_password, clean_username
from apps.audit import services as audit
from apps.farms.context import farm_context
from apps.farms.models import Farm, FarmDomain
from apps.farms.starter import apply_starter_template
from apps.subscriptions import services as subscriptions

from .addresses import AddressError, clean_label, host_for

_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no look-alike characters


class ProvisionError(ValueError):
    """Nothing was created; the message says what to fix."""


@dataclass(frozen=True)
class Provisioned:
    farm: Farm
    host: str
    owner_username: str
    password: str | None  # only when the system made it; shown once, never stored in clear


def generate_password() -> str:
    """Sixteen characters from an alphabet without look-alikes; passes the farm's validators."""
    return "".join(secrets.choice(_ALPHABET) for _ in range(16))


def provision_farm(
    *,
    name: Any,
    address: Any,
    owner_username: Any,
    owner_password: Any = None,
    owner_display_name: Any = "",
    time_zone: Any = "UTC",
    currency_label: Any = "",
    phone: Any = "",
    street: Any = "",
    operator: Any = None,
) -> Provisioned:
    """Make a farm: address, profile, Trial, the Owner (who must replace the first password),
    the starter template, and an audit line in the new farm's log and in the platform log."""
    farm_name = str(name or "").strip()
    if not 2 <= len(farm_name) <= 200:
        raise ProvisionError("Give the farm a name of 2 to 200 characters")
    zone = str(time_zone or "UTC").strip()
    if zone not in zoneinfo.available_timezones():
        raise ProvisionError(f"Unknown time zone: {zone}")
    currency = str(currency_label or "").strip()
    if len(currency) > 10:
        raise ProvisionError("The currency label is at most 10 characters")
    try:
        label = clean_label(address)
        username = clean_username(owner_username)
        generated = owner_password in (None, "")
        secret = check_new_password(
            generate_password() if generated else owner_password,
            username,
            str(owner_display_name or ""),
        )
    except (AddressError, UserError) as exc:
        raise ProvisionError(str(exc)) from exc
    host = host_for(label)
    if FarmDomain.objects.filter(host=host).exists():
        raise ProvisionError("That address is already taken")

    try:
        with transaction.atomic():
            farm = Farm.objects.create(name=farm_name, time_zone=zone, currency_label=currency)
            FarmDomain.objects.create(farm=farm, host=host)  # Trial starts with the farm (signal)
            owner = Person.objects.create_person(
                password=secret,
                display_name=str(owner_display_name or "").strip()[:150],
                must_change_password=True,
            )
            with farm_context(farm):
                apply_starter_template()
                _profile(phone, street)
                Membership.objects.create(person=owner, role="owner", farm_username=username)
                audit.record(
                    operator,
                    "farm.provisioned",
                    "Farm",
                    farm.pk,
                    None,
                    {"address": host, "owner": username, "time_zone": zone},
                )
            subscriptions.platform_audit(
                operator,
                "farm.provisioned",
                farm,
                after={"address": host, "plan": "trial", "time_zone": zone},
            )
    except IntegrityError as exc:
        raise ProvisionError("That address or username is already taken") from exc
    return Provisioned(farm, host, username, secret if generated else None)


def _profile(phone: Any, street: Any) -> None:
    from apps.farms.models import FarmProfile

    profile = FarmProfile.objects.get()
    profile.phone = str(phone or "").strip()[:40]
    profile.address = str(street or "").strip()[:255]
    profile.save()
