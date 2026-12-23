"""The one table reports own: stock left on the last day of a month (FR-RP9).

It is not a financial document: it is typed by the Owner, posts nothing and needs no approval.
Reports use it to move a month's sales and feed cost between months. A re-entry replaces the row
and the change is audited.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.farms.models import FarmOwned
from apps.masters.models import Item


class LeftoverStock(FarmOwned):
    month = models.DateField(help_text="First day of the month the stock was left at the end of")
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="+")
    # Eggs for an egg grade, Bags for feed.
    quantity = models.PositiveIntegerField()
    # Feed only: cost of one Bag, taken from the latest feed bills unless the Owner adjusts it.
    unit_cost = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    entered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    entered_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "month", "item"], name="reports_leftover_farm_month_item_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(unit_cost__isnull=True) | models.Q(unit_cost__gte=0),
                name="reports_leftover_cost_not_negative",
            ),
        ]
