from __future__ import annotations

from decimal import Decimal

from django.db.models import DecimalField, QuerySet, Sum, Value
from django.db.models.functions import Coalesce

from .models import Customer

_ZERO = Value(Decimal("0.00"), output_field=DecimalField(max_digits=14, decimal_places=2))


def customers_with_balances() -> QuerySet[Customer]:
    """Each customer with what they owe, from their 1200 journal lines (FR-C3)."""
    return Customer.objects.annotate(
        debit_total=Coalesce(Sum("lines__debit"), _ZERO),
        credit_total=Coalesce(Sum("lines__credit"), _ZERO),
    ).order_by("name", "id")


def over_limit(customer: Customer, balance: Decimal) -> bool:
    """Highlight only: a customer over the limit is flagged, never blocked (rule 13)."""
    return customer.credit_limit is not None and balance > customer.credit_limit


def annotated_balance(customer: Customer) -> Decimal:
    """Balance of a customer fetched through customers_with_balances()."""
    return customer.debit_total - customer.credit_total  # type: ignore[attr-defined,no-any-return]
