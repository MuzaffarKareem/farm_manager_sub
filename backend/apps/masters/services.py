"""All changes to customers, items and categories (FR-C1, FR-I3). Audited; nothing is deleted."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import transaction

from apps.accounts.services import require_member
from apps.audit import services as audit

from .models import Customer, Item, ItemCategory


class MasterError(ValueError):
    """A rule of the lists was broken."""


def to_money(value: Any, what: str) -> Decimal:
    if value is None or value == "":
        raise MasterError(f"{what} is required")
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise MasterError(f"{what} is not a number") from exc
    if number != number.quantize(Decimal("0.01")):
        raise MasterError(f"{what} has at most 2 decimal places")
    return number


def _limit(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None  # blank = unlimited
    limit = to_money(value, "Credit limit")
    if limit < 0:
        raise MasterError("Credit limit cannot be negative")
    return limit


def _name(value: Any, what: str) -> str:
    name = str(value or "").strip()
    if not name:
        raise MasterError(f"{what} is required")
    return name


def _snapshot(obj: Any, names: list[str]) -> dict[str, str]:
    return {n: str(getattr(obj, n)) for n in names}


CUSTOMER_FIELDS = ["name", "phone", "address", "notes", "credit_limit"]


def create_customer(*, actor: Any, **fields: Any) -> Customer:
    require_member(actor)
    with transaction.atomic():
        customer = Customer.objects.create(
            name=_name(fields.get("name"), "Name"),
            phone=str(fields.get("phone", "")).strip(),
            address=str(fields.get("address", "")).strip(),
            notes=str(fields.get("notes", "")),
            credit_limit=_limit(fields.get("credit_limit")),
        )
        audit.record(
            actor,
            "customer.created",
            "customer",
            customer.pk,
            after=_snapshot(customer, CUSTOMER_FIELDS),
        )
    return customer


def update_customer(customer: Customer, *, actor: Any, **changes: Any) -> Customer:
    require_member(actor)
    unknown = set(changes) - set(CUSTOMER_FIELDS)
    if unknown:
        raise MasterError(f"Cannot change: {', '.join(sorted(unknown))}")
    with transaction.atomic():
        locked = Customer.objects.select_for_update().get(pk=customer.pk)
        before = _snapshot(locked, list(changes))
        if "name" in changes:
            locked.name = _name(changes["name"], "Name")
        for plain in ("phone", "address", "notes"):
            if plain in changes:
                setattr(locked, plain, str(changes[plain]))
        if "credit_limit" in changes:
            locked.credit_limit = _limit(changes["credit_limit"])
        locked.save()
        audit.record(
            actor,
            "customer.updated",
            "customer",
            locked.pk,
            before,
            _snapshot(locked, list(changes)),
        )
    return locked


def set_customer_active(customer: Customer, *, actor: Any, active: bool) -> Customer:
    """Deactivate, never delete. The Walk-in customer can never be deactivated (FR-C2)."""
    require_member(actor)
    with transaction.atomic():
        locked = Customer.objects.select_for_update().get(pk=customer.pk)
        if locked.is_walk_in and not active:
            raise MasterError("The Walk-in customer cannot be deactivated")
        before = {"is_active": str(locked.is_active)}
        locked.is_active = active
        locked.save()
        audit.record(
            actor,
            "customer.activated" if active else "customer.deactivated",
            "customer",
            locked.pk,
            before,
            {"is_active": str(active)},
        )
    return locked


def has_duplicate_name(name: str, exclude_pk: int | None = None) -> bool:
    """Names are not unique; the screen only warns (decision 4)."""
    qs = Customer.objects.filter(name__iexact=name.strip())
    return qs.exclude(pk=exclude_pk).exists() if exclude_pk else qs.exists()


# --- items and categories -------------------------------------------------------------------


def create_category(*, actor: Any, name: Any) -> ItemCategory:
    require_member(actor)
    with transaction.atomic():
        category = ItemCategory.objects.create(name=_name(name, "Name"))
        audit.record(
            actor, "category.created", "category", category.pk, after={"name": category.name}
        )
    return category


def create_item(
    *, actor: Any, name: Any, category: ItemCategory, kind: str, default_box_rate: Any = None
) -> Item:
    require_member(actor)
    if kind not in Item.Kind.values:
        raise MasterError("Unknown item kind")
    if not category.is_active:
        raise MasterError("That category is inactive")
    rate = None
    if default_box_rate not in (None, ""):
        if kind != Item.Kind.EGG:
            raise MasterError("Only egg items have a default Box rate")
        rate = to_money(default_box_rate, "Box rate")
        if rate < 0:
            raise MasterError("Box rate cannot be negative")
    with transaction.atomic():
        item = Item.objects.create(
            name=_name(name, "Name"), category=category, kind=kind, default_box_rate=rate
        )
        audit.record(
            actor,
            "item.created",
            "item",
            item.pk,
            after=_snapshot(item, ["name", "kind", "default_box_rate"]),
        )
    return item


def update_item(item: Item, *, actor: Any, **changes: Any) -> Item:
    require_member(actor)
    unknown = set(changes) - {"name", "default_box_rate"}
    if unknown:
        raise MasterError(f"Cannot change: {', '.join(sorted(unknown))}")
    with transaction.atomic():
        locked = Item.objects.select_for_update().get(pk=item.pk)
        before = _snapshot(locked, list(changes))
        if "name" in changes:
            locked.name = _name(changes["name"], "Name")
        if "default_box_rate" in changes:
            value = changes["default_box_rate"]
            if value in (None, ""):
                locked.default_box_rate = None
            elif locked.kind != Item.Kind.EGG:
                raise MasterError("Only egg items have a default Box rate")
            else:
                locked.default_box_rate = to_money(value, "Box rate")
        locked.save()
        audit.record(
            actor, "item.updated", "item", locked.pk, before, _snapshot(locked, list(changes))
        )
    return locked


def set_item_active(item: Item, *, actor: Any, active: bool) -> Item:
    require_member(actor)
    with transaction.atomic():
        locked = Item.objects.select_for_update().get(pk=item.pk)
        before = {"is_active": str(locked.is_active)}
        locked.is_active = active
        locked.save()
        audit.record(
            actor,
            "item.activated" if active else "item.deactivated",
            "item",
            locked.pk,
            before,
            {"is_active": str(active)},
        )
    return locked
