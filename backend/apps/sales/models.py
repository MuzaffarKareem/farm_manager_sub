from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import models

from apps.approvals.locking import LockTargets
from apps.approvals.models import FinancialDocument
from apps.approvals.registry import register
from apps.farms.models import FarmOwned
from apps.ledger.services import LineSpec
from apps.masters.models import Customer, Item, Unit


@register
class Invoice(FinancialDocument):
    """Sales invoice INV (FR-S1..S5). Posts Dr 1200 / Cr 4000 (4010 feed); discount Dr 4200."""

    doc_type = "INV"
    is_invoice = True
    editable_fields = ("memo", "doc_date", "customer", "discount", "lines")

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="+")
    lines_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    discount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    net_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "number"], name="sales_invoice_farm_number_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(discount=0)
                | models.Q(discount__gt=0, discount__lt=models.F("lines_total")),
                name="sales_invoice_discount_less_than_lines",
            ),
            models.CheckConstraint(
                condition=models.Q(net_total=models.F("lines_total") - models.F("discount")),
                name="sales_invoice_net_is_lines_minus_discount",
            ),
        ]
        indexes = [
            models.Index(
                fields=["farm", "customer", "doc_date"], name="sales_inv_farm_cust_date_idx"
            )
        ]

    def lock_targets(self) -> LockTargets:
        return LockTargets(parties=[(Customer, [self.customer_id])])

    def snapshot(self) -> dict[str, str]:
        data = {
            name: str(getattr(self, name))
            for name in ("memo", "doc_date", "customer_id", "discount")
        }
        data["lines"] = "; ".join(self.describe_lines())
        return data

    def describe_lines(self) -> list[str]:
        out = []
        for line in (
            self.lines.select_related("item").prefetch_related("parts__unit").order_by("position")
        ):
            parts = ",".join(f"{p.quantity} {p.unit.code}" for p in line.parts.all())
            out.append(f"{line.item.name} @ {line.rate} [{parts}] = {line.amount}")
        return out

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_invoice_edit

        apply_invoice_edit(self, changes)

    def check_can_reverse(self) -> None:
        """FR-A10: an invoice with approved returns waits until they are reversed."""
        from apps.approvals.services import InvalidState
        from apps.returns.services import approved_returns

        numbers = approved_returns(self.pk)
        if numbers:
            raise InvalidState(
                f"{self.number} has approved returns ({', '.join(numbers)}); reverse them first"
            )
        super().check_can_reverse()

    def describe(self) -> str:
        return f"{self.customer.name}: {self.net_total:,.2f}"

    def build_lines(self) -> list[LineSpec]:
        lines = list(self.lines.select_related("item"))
        egg = sum((ln.amount for ln in lines if ln.item.kind == Item.Kind.EGG), Decimal("0.00"))
        feed = sum((ln.amount for ln in lines if ln.item.kind == Item.Kind.FEED), Decimal("0.00"))
        specs = [LineSpec("1200", debit=self.net_total, customer_id=self.customer_id)]
        if self.discount > 0:
            specs.append(LineSpec("4200", debit=self.discount))
        if egg:
            specs.append(LineSpec("4000", credit=egg))
        if feed:
            specs.append(LineSpec("4010", credit=feed))
        return specs


class InvoiceLine(FarmOwned):
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="lines")
    position = models.PositiveSmallIntegerField()
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="+")
    # Box rate for egg lines; rate per Bag for feed lines (FR-S2, FR-I2).
    rate = models.DecimalField(max_digits=14, decimal_places=2)
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["invoice", "position"], name="sales_line_invoice_position_uniq"
            ),
            models.CheckConstraint(condition=models.Q(rate__gt=0), name="sales_line_rate_positive"),
        ]


class InvoiceLinePart(FarmOwned):
    """Boxes, Trays and Eggs "kept as typed" on a line (FR-S2)."""

    line = models.ForeignKey(InvoiceLine, on_delete=models.PROTECT, related_name="parts")
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["line", "unit"], name="sales_part_line_unit_uniq"),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="sales_part_quantity_positive"
            ),
        ]


@register
class CustomerOpeningBalance(FinancialDocument):
    """What a customer owed at go-live (FR-C5): Dr 1200 / Cr 3900."""

    doc_type = "OB"
    editable_fields = ("memo", "doc_date", "amount")

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "number"], name="sales_ob_farm_number_uniq"),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="sales_ob_amount_positive"
            ),
        ]

    def lock_targets(self) -> LockTargets:
        return LockTargets(parties=[(Customer, [self.customer_id])])

    def describe(self) -> str:
        return f"{self.customer.name} owed {self.amount:,.2f}"

    def build_lines(self) -> list[LineSpec]:
        return [
            LineSpec("1200", debit=self.amount, customer_id=self.customer_id),
            LineSpec("3900", credit=self.amount),
        ]
