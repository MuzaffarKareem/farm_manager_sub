"""Totals by head, from the ledger (FR-E4)."""

from __future__ import annotations

import datetime
from decimal import Decimal

from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce

from .models import ExpenseHead


def totals_by_head(
    start: datetime.date | None, end: datetime.date | None
) -> list[dict[str, object]]:
    """What each head cost in the period: its debits less money returned on it (credits).
    Read from journal lines, so reversals net out and only approved entries count."""
    zero = Value(Decimal("0.00"), output_field=DecimalField(max_digits=14, decimal_places=2))
    window = Q()
    if start is not None:
        window &= Q(account__lines__entry__date__gte=start)
    if end is not None:
        window &= Q(account__lines__entry__date__lte=end)
    rows = (
        ExpenseHead.objects.annotate(
            debit_total=Coalesce(Sum("account__lines__debit", filter=window), zero),
            credit_total=Coalesce(Sum("account__lines__credit", filter=window), zero),
        )
        .select_related("account")
        .order_by("account__code")
    )
    return [
        {"head_id": h.pk, "head": h.name, "total": f"{h.debit_total - h.credit_total:.2f}"}
        for h in rows
    ]
