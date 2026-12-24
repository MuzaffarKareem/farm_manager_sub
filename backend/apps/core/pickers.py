"""Picker lists (decision 3): a person who can only CREATE documents still needs to choose a
customer, an item or an account. These routes give names and ids only (never balances, limits,
totals or notes). The full lists with figures need the ``.view`` code."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import HasAnyPermission
from apps.cash.models import FinancialAccount
from apps.expenses.models import ExpenseHead
from apps.masters.models import Customer, Item
from apps.partners.models import Partner
from apps.purchases.models import PurchaseItem, Vendor

# kind -> (model, extra fields shown, codes that unlock it). The unlocking codes are written out
# here and tested row by row (tests/accounts/test_pickers.py).
PICKERS: dict[str, tuple[Any, tuple[str, ...], tuple[str, ...]]] = {
    "customers": (
        Customer,
        ("is_walk_in",),
        ("masters.view", "sales.create", "payments.create", "returns.create"),
    ),
    "items": (Item, ("kind",), ("masters.view", "sales.create", "returns.create")),
    "accounts": (
        FinancialAccount,
        ("kind",),
        (
            "masters.view",
            "sales.create",
            "payments.create",
            "cash.create",
            "expenses.create",
            "partners.create",
            "purchases.create",
        ),
    ),
    "vendors": (Vendor, (), ("masters.view", "purchases.create")),
    "purchase-items": (PurchaseItem, (), ("masters.view", "purchases.create")),
    "heads": (ExpenseHead, (), ("masters.view", "expenses.create")),
    "partners": (Partner, (), ("partners.view", "partners.create", "expenses.create")),
}


def _make(model: Any, extra: tuple[str, ...], codes: tuple[str, ...]) -> Callable[..., Response]:
    @api_view(["GET"])
    @permission_classes([HasAnyPermission(*codes)])
    def view(request: Request) -> Response:
        rows = model.objects.filter(is_active=True).order_by("name")
        return Response(
            [{"id": r.pk, "name": r.name, **{f: getattr(r, f) for f in extra}} for r in rows]
        )

    return view


VIEWS = {kind: _make(*spec) for kind, spec in PICKERS.items()}
