"""Sales returns (FR-R1..R4): goods coming back against one approved invoice."""

from __future__ import annotations

from typing import Any

from django.db import models

from apps.approvals.locking import LockTargets
from apps.approvals.models import FinancialDocument
from apps.approvals.registry import register
from apps.farms.models import FarmOwned
from apps.ledger.services import LineSpec
from apps.masters.models import Customer, Item, Unit
from apps.sales.models import Invoice


@register
class SalesReturn(FinancialDocument):
    """Posts Dr 4100 Sales Returns / Cr 1200 (customer). It is credited to its own invoice
    first (FIFO ``direct_credit``); only the invoice's remaining open amount is reduced."""

    doc_type = "RET"
    editable_fields = ("memo", "doc_date", "lines")

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="returns")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "number"], name="returns_return_farm_number_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="returns_return_amount_positive"
            ),
        ]
        indexes = [models.Index(fields=["farm", "invoice"], name="returns_farm_invoice_idx")]

    def lock_targets(self) -> LockTargets:
        return LockTargets(
            parties=[(Customer, [self.customer_id])], invoices=[(Invoice, [self.invoice_id])]
        )

    def snapshot(self) -> dict[str, str]:
        data = {name: str(getattr(self, name)) for name in ("memo", "doc_date", "invoice_id")}
        out = []
        for ln in self.lines.select_related("item").prefetch_related("parts__unit"):
            parts = ",".join(f"{p.quantity} {p.unit.code}" for p in ln.parts.all())
            out.append(f"{ln.item.name} @ {ln.rate} [{parts}] = {ln.amount}")
        data["lines"] = "; ".join(out)
        return data

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_return_edit

        apply_return_edit(self, changes)

    def lock_for_posting(self) -> None:
        from .services import check_return_at_approval

        check_return_at_approval(self)
        super().lock_for_posting()

    def describe(self) -> str:
        return f"{self.customer.name}: return {self.amount:,.2f} against {self.invoice.number}"

    def build_lines(self) -> list[LineSpec]:
        return [
            LineSpec("4100", debit=self.amount),
            LineSpec("1200", credit=self.amount, customer_id=self.customer_id),
        ]


class ReturnLine(FarmOwned):
    sales_return = models.ForeignKey(SalesReturn, on_delete=models.PROTECT, related_name="lines")
    position = models.PositiveSmallIntegerField()
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="+")
    rate = models.DecimalField(max_digits=14, decimal_places=2)
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["sales_return", "position"], name="returns_line_return_position_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(rate__gt=0), name="returns_line_rate_positive"
            ),
        ]


class ReturnLinePart(FarmOwned):
    line = models.ForeignKey(ReturnLine, on_delete=models.PROTECT, related_name="parts")
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["line", "unit"], name="returns_part_line_unit_uniq"),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="returns_part_quantity_positive"
            ),
        ]
