from __future__ import annotations

from decimal import Decimal

from apps.approvals.models import Status

from .models import InvoiceLine


def last_rates() -> dict[int, Decimal]:
    """The most recent rate typed for each item, so a new line is pre-filled (FR-S13)."""
    rows = (
        InvoiceLine.objects.exclude(invoice__status__in=[Status.REJECTED, Status.CANCELLED])
        .order_by("item_id", "-invoice__doc_date", "-invoice_id", "-position")
        .values_list("item_id", "rate")
    )
    rates: dict[int, Decimal] = {}
    for item_id, rate in rows:
        rates.setdefault(item_id, rate)
    return rates
