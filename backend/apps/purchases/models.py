"""Vendors, purchase items, bills, vendor payments and opening balances (FR-V1..V6)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import models

from apps.approvals.locking import LockTargets
from apps.approvals.models import FinancialDocument
from apps.approvals.registry import register
from apps.cash.models import FinancialAccount
from apps.expenses.models import ExpenseHead
from apps.farms.models import FarmOwned
from apps.ledger.services import LineSpec


class Vendor(FarmOwned):
    """Someone the farm buys from on credit (FR-V1). Never deleted; the balance is computed
    from the 2100 lines that name this vendor, never stored."""

    name = models.CharField(max_length=150)
    phone = models.CharField(max_length=40, blank=True)
    address = models.CharField(max_length=255, blank=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "name"], name="purchases_vendor_farm_name_uniq")
        ]


class PurchaseItem(FarmOwned):
    """What a bill line buys (FR-V2). No stock is kept: a purchase is an expense of the item's
    head. ``unit_label`` is only text shown on bills."""

    name = models.CharField(max_length=100)
    unit_label = models.CharField(max_length=20)
    default_rate = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    head = models.ForeignKey(ExpenseHead, on_delete=models.PROTECT, related_name="+")
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "name"], name="purchases_item_farm_name_uniq"),
            models.CheckConstraint(
                condition=models.Q(default_rate__isnull=True) | models.Q(default_rate__gt=0),
                name="purchases_item_default_rate_positive",
            ),
        ]


@register
class VendorOpeningBalance(FinancialDocument):
    """What the farm owed a vendor at go-live (FR-V6): Dr 3900 / Cr 2100."""

    doc_type = "VOB"
    editable_fields = ("memo", "doc_date", "amount")

    vendor = models.ForeignKey(Vendor, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "number"], name="purchases_vob_farm_number_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="purchases_vob_amount_positive"
            ),
        ]

    def lock_targets(self) -> LockTargets:
        return LockTargets(parties=[(Vendor, [self.vendor_id])])

    def describe(self) -> str:
        return f"{self.vendor.name}: owed at start {self.amount:,.2f}"

    def build_lines(self) -> list[LineSpec]:
        return [
            LineSpec("3900", debit=self.amount),
            LineSpec("2100", credit=self.amount, vendor_id=self.vendor_id),
        ]


@register
class PurchaseBill(FinancialDocument):
    """A bill from a vendor (FR-V3): Dr each line's head account / Cr 2100 (vendor); one
    discount on the whole bill is Cr 5800 (Purchase Discounts)."""

    doc_type = "BILL"
    editable_fields = ("memo", "doc_date", "vendor", "vendor_bill_no", "discount", "lines")

    vendor = models.ForeignKey(Vendor, on_delete=models.PROTECT, related_name="+")
    vendor_bill_no = models.CharField(max_length=60, blank=True)
    lines_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    discount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    net_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "number"], name="purchases_bill_farm_number_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(discount=0)
                | models.Q(discount__gt=0, discount__lt=models.F("lines_total")),
                name="purchases_bill_discount_less_than_lines",
            ),
            models.CheckConstraint(
                condition=models.Q(net_total=models.F("lines_total") - models.F("discount")),
                name="purchases_bill_net_is_lines_minus_discount",
            ),
        ]
        indexes = [
            models.Index(fields=["farm", "vendor", "doc_date"], name="bill_farm_vendor_date_idx")
        ]

    def lock_targets(self) -> LockTargets:
        return LockTargets(parties=[(Vendor, [self.vendor_id])])

    def snapshot(self) -> dict[str, str]:
        data = {
            name: str(getattr(self, name))
            for name in ("memo", "doc_date", "vendor_id", "vendor_bill_no", "discount")
        }
        data["lines"] = "; ".join(
            f"{ln.item.name} {ln.quantity} x {ln.rate} = {ln.amount}"
            for ln in self.lines.select_related("item").order_by("position")
        )
        return data

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_bill_edit

        apply_bill_edit(self, changes)

    def describe(self) -> str:
        return f"{self.vendor.name}: {self.net_total:,.2f}"

    def build_lines(self) -> list[LineSpec]:
        by_account: dict[str, Decimal] = {}
        for ln in self.lines.select_related("item__head__account"):
            code = ln.item.head.account.code
            by_account[code] = by_account.get(code, Decimal("0.00")) + ln.amount
        specs = [LineSpec(code, debit=amount) for code, amount in sorted(by_account.items())]
        specs.append(LineSpec("2100", credit=self.net_total, vendor_id=self.vendor_id))
        if self.discount > 0:
            specs.append(LineSpec("5800", credit=self.discount))
        return specs


class PurchaseBillLine(FarmOwned):
    bill = models.ForeignKey(PurchaseBill, on_delete=models.PROTECT, related_name="lines")
    position = models.PositiveSmallIntegerField()
    item = models.ForeignKey(PurchaseItem, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    rate = models.DecimalField(max_digits=14, decimal_places=2)
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["bill", "position"], name="purchases_billline_bill_position_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0, rate__gt=0), name="purchases_billline_positive"
            ),
        ]


@register
class VendorPayment(FinancialDocument):
    """Paying a vendor (FR-V5): Dr 2100 / Cr Farm Cash, a bank or custody. Never an expense.
    ``bill`` only records which bill form it was typed on ("paid now"); FIFO decides what it
    settles."""

    doc_type = "VPAY"
    editable_fields = ("memo", "doc_date", "vendor", "financial_account", "amount")

    vendor = models.ForeignKey(Vendor, on_delete=models.PROTECT, related_name="+")
    financial_account = models.ForeignKey(
        FinancialAccount, on_delete=models.PROTECT, related_name="+"
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    bill = models.ForeignKey(
        PurchaseBill, null=True, blank=True, on_delete=models.PROTECT, related_name="payments"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "number"], name="purchases_vpay_farm_number_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="purchases_vpay_amount_positive"
            ),
        ]
        indexes = [
            models.Index(fields=["farm", "vendor", "doc_date"], name="vpay_farm_vendor_date_idx")
        ]

    def lock_targets(self) -> LockTargets:
        return LockTargets(
            parties=[(Vendor, [self.vendor_id])],
            financial_accounts=[(FinancialAccount, [self.financial_account_id])],
        )

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_vendor_payment_edit

        apply_vendor_payment_edit(self, changes)

    def describe(self) -> str:
        return f"{self.vendor.name}: {self.amount:,.2f} from {self.financial_account.name}"

    def build_lines(self) -> list[LineSpec]:
        account = FinancialAccount.objects.get(pk=self.financial_account_id)
        return [
            LineSpec("2100", debit=self.amount, vendor_id=self.vendor_id),
            account.line(credit=self.amount),
        ]


@register
class VendorCreditNote(FinancialDocument):
    """A credit note from a vendor (FR-V7): Dr 2100 (vendor).
    ``goods`` (items sent back): Cr each item's expense account; ``discount``: Cr 5800.
    It settles the vendor's oldest debts by FIFO like a payment."""

    doc_type = "VCN"
    editable_fields = ("memo", "doc_date", "vendor", "amount", "lines")

    class Kind(models.TextChoices):
        GOODS = "goods", "Goods returned"
        DISCOUNT = "discount", "Discount"

    vendor = models.ForeignKey(Vendor, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "number"], name="purchases_vcn_farm_number_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="purchases_vcn_amount_positive"
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=["goods", "discount"]), name="purchases_vcn_kind_valid"
            ),
        ]
        indexes = [
            models.Index(fields=["farm", "vendor", "doc_date"], name="vcn_farm_vendor_date_idx")
        ]

    def lock_targets(self) -> LockTargets:
        return LockTargets(parties=[(Vendor, [self.vendor_id])])

    def snapshot(self) -> dict[str, str]:
        data = {
            name: str(getattr(self, name))
            for name in ("memo", "doc_date", "vendor_id", "kind", "amount")
        }
        data["lines"] = "; ".join(
            f"{ln.item.name} {ln.quantity} x {ln.rate} = {ln.amount}"
            for ln in self.lines.select_related("item").order_by("position")
        )
        return data

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_credit_note_edit

        apply_credit_note_edit(self, changes)

    def describe(self) -> str:
        what = "goods returned" if self.kind == self.Kind.GOODS else "discount"
        return f"{self.vendor.name}: credit {self.amount:,.2f} ({what})"

    def build_lines(self) -> list[LineSpec]:
        specs = [LineSpec("2100", debit=self.amount, vendor_id=self.vendor_id)]
        if self.kind == self.Kind.DISCOUNT:
            return [*specs, LineSpec("5800", credit=self.amount)]
        by_account: dict[str, Decimal] = {}
        for ln in self.lines.select_related("item__head__account"):
            code = ln.item.head.account.code
            by_account[code] = by_account.get(code, Decimal("0.00")) + ln.amount
        return [*specs, *(LineSpec(c, credit=a) for c, a in sorted(by_account.items()))]


class VendorCreditNoteLine(FarmOwned):
    note = models.ForeignKey(VendorCreditNote, on_delete=models.PROTECT, related_name="lines")
    position = models.PositiveSmallIntegerField()
    item = models.ForeignKey(PurchaseItem, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    rate = models.DecimalField(max_digits=14, decimal_places=2)
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["note", "position"], name="purchases_vcnline_note_position_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0, rate__gt=0), name="purchases_vcnline_positive"
            ),
        ]
