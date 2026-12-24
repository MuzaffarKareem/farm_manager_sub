from __future__ import annotations

import datetime
from typing import Any

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import HasPermission
from apps.core.api import body, handled
from apps.ledger.selectors import customer_statement
from apps.masters import selectors, services
from apps.masters.models import Customer, Item, ItemCategory, Unit
from apps.masters.services import MasterError
from apps.payments.selectors import customer_credit


def _customer(c: Customer, balance: Any = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": c.pk,
        "name": c.name,
        "phone": c.phone,
        "address": c.address,
        "notes": c.notes,
        "credit_limit": None if c.credit_limit is None else f"{c.credit_limit:.2f}",
        "is_active": c.is_active,
        "is_walk_in": c.is_walk_in,
    }
    if balance is not None:
        data["balance"] = f"{balance:.2f}"
        data["over_limit"] = selectors.over_limit(c, balance)
        data["credit"] = f"{customer_credit(c.pk):.2f}"
    return data


def _item(i: Item) -> dict[str, Any]:
    return {
        "id": i.pk,
        "name": i.name,
        "kind": i.kind,
        "category": i.category.name,
        "category_id": i.category_id,
        "default_box_rate": None if i.default_box_rate is None else f"{i.default_box_rate:.2f}",
        "is_active": i.is_active,
    }


@api_view(["GET", "POST"])
@permission_classes([HasPermission("masters.view", write="masters.change")])
@handled(MasterError)
def customers(request: Request) -> Response:
    if request.method == "GET":
        rows = [
            _customer(c, selectors.annotated_balance(c))
            for c in selectors.customers_with_balances()
        ]
        return Response(rows)
    data = body(request)
    customer = services.create_customer(actor=request.user, **data)
    out = _customer(customer, 0)
    out["duplicate_name"] = services.has_duplicate_name(customer.name, exclude_pk=customer.pk)
    return Response(out, status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("masters.view", write="masters.change")])
@handled(MasterError)
def customer_detail(request: Request, pk: int) -> Response:
    customer = get_object_or_404(selectors.customers_with_balances(), pk=pk)
    if request.method == "PATCH":
        customer = services.update_customer(customer, actor=request.user, **body(request))
        customer = get_object_or_404(selectors.customers_with_balances(), pk=pk)
    return Response(_customer(customer, selectors.annotated_balance(customer)))


@api_view(["POST"])
@permission_classes([HasPermission("masters.change")])
@handled(MasterError)
def customer_set_active(request: Request, pk: int, action: str) -> Response:
    if action not in ("activate", "deactivate"):
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    customer = get_object_or_404(Customer.objects, pk=pk)
    customer = services.set_customer_active(
        customer, actor=request.user, active=action == "activate"
    )
    return Response(_customer(customer))


@api_view(["GET"])
@permission_classes([HasPermission("masters.view")])
def units(request: Request) -> Response:
    return Response(list(Unit.objects.order_by("id").values("id", "code", "name", "eggs")))


@api_view(["GET", "POST"])
@permission_classes([HasPermission("masters.view", write="masters.change")])
@handled(MasterError)
def items(request: Request) -> Response:
    if request.method == "GET":
        qs = Item.objects.select_related("category").order_by("category__name", "name")
        return Response([_item(i) for i in qs])
    data = body(request)
    category = get_object_or_404(ItemCategory.objects, pk=data.get("category_id"))
    item = services.create_item(
        actor=request.user,
        name=data.get("name"),
        category=category,
        kind=str(data.get("kind", "")),
        default_box_rate=data.get("default_box_rate"),
    )
    return Response(_item(item), status=status.HTTP_201_CREATED)


@api_view(["PATCH"])
@permission_classes([HasPermission("masters.change")])
@handled(MasterError)
def item_detail(request: Request, pk: int) -> Response:
    item = get_object_or_404(Item.objects.select_related("category"), pk=pk)
    item = services.update_item(item, actor=request.user, **body(request))
    return Response(_item(item))


@api_view(["POST"])
@permission_classes([HasPermission("masters.change")])
@handled(MasterError)
def item_set_active(request: Request, pk: int, action: str) -> Response:
    if action not in ("activate", "deactivate"):
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    item = get_object_or_404(Item.objects.select_related("category"), pk=pk)
    item = services.set_item_active(item, actor=request.user, active=action == "activate")
    return Response(_item(item))


@api_view(["GET", "POST"])
@permission_classes([HasPermission("masters.view", write="masters.change")])
@handled(MasterError)
def categories(request: Request) -> Response:
    if request.method == "GET":
        return Response(
            list(ItemCategory.objects.order_by("name").values("id", "name", "is_active"))
        )
    category = services.create_category(actor=request.user, name=body(request).get("name"))
    return Response({"id": category.pk, "name": category.name, "is_active": True}, status=201)


def _opt_date(value: Any, what: str) -> datetime.date | None:
    if not value:
        return None
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise MasterError(f"{what} must be YYYY-MM-DD") from exc


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
@handled(MasterError)
def statement(request: Request, pk: int) -> Response:
    """Customer statement for a period (FR-C4)."""
    customer = get_object_or_404(Customer.objects, pk=pk)
    start = _opt_date(request.query_params.get("from"), "From")
    end = _opt_date(request.query_params.get("to"), "To")
    data = customer_statement(customer.pk, start, end)
    return Response(
        {
            "customer": {
                "id": customer.pk,
                "name": customer.name,
                "phone": customer.phone,
                "address": customer.address,
            },
            "from": start,
            "to": end,
            **data,
        }
    )
