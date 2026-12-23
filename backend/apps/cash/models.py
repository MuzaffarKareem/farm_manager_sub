from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import models

from apps.approvals.locking import LockTargets
from apps.approvals.models import FinancialDocument
from apps.approvals.registry import register
from apps.core.money import ZERO
from apps.farms.models import FarmOwned
from apps.ledger.services import LineSpec


class FinancialAccount(FarmOwned):
    """Farm Cash or a bank account. Its balance is computed from journal lines (FR-K1).

    M3 holds only what payments need; transfers, counts and overdraft checks arrive in M4.
    """

    class Kind(models.TextChoices):
        FARM_CASH = "farm_cash", "Farm Cash"
        BANK = "bank", "Bank account"
        CUSTODY = "custody", "Partner custody"

    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    is_active = models.BooleanField(default=True)
    # Set for a partner's custody account (one per partner, made with the partner).
    partner = models.OneToOneField(
        "partners.Partner", null=True, blank=True, on_delete=models.PROTECT, related_name="custody"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "name"], name="cash_account_farm_name_uniq"),
            models.UniqueConstraint(
                fields=["farm"], condition=models.Q(kind="farm_cash"), name="cash_single_farm_cash"
            ),
            models.CheckConstraint(
                condition=models.Q(kind="bank") | models.Q(is_active=True),
                name="cash_farm_cash_always_active",
            ),
            models.CheckConstraint(
                condition=(models.Q(kind="custody", partner__isnull=False))
                | (~models.Q(kind="custody") & models.Q(partner__isnull=True)),
                name="cash_custody_has_partner",
            ),
        ]

    @property
    def ledger_code(self) -> str:
        return {"farm_cash": "1010", "bank": "1020", "custody": "1300"}[self.kind]

    @property
    def holds_cash(self) -> bool:
        """Farm Cash and bank accounts never go negative; custody may (rule 10, 11)."""
        return self.kind != self.Kind.CUSTODY

    def line(self, *, debit: Decimal = ZERO, credit: Decimal = ZERO) -> LineSpec:
        """The journal line for money moving in (debit) or out (credit) of this account."""
        return LineSpec(
            self.ledger_code,
            debit=debit,
            credit=credit,
            financial_account_id=self.pk,
            partner_id=self.partner_id,
        )


def _locks(*account_ids: int) -> LockTargets:
    return LockTargets(financial_accounts=[(FinancialAccount, list(account_ids))])


@register
class CashOpeningBalance(FinancialDocument):
    """What an account held at go-live (FR-K3): Dr the account / Cr 3900."""

    doc_type = "COB"
    editable_fields = ("memo", "doc_date", "financial_account", "amount")

    financial_account = models.ForeignKey(
        FinancialAccount, on_delete=models.PROTECT, related_name="+"
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "number"], name="cash_cob_farm_number_uniq"),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="cash_cob_amount_positive"
            ),
        ]

    def lock_targets(self) -> LockTargets:
        return _locks(self.financial_account_id)

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_cash_edit

        apply_cash_edit(self, changes)

    def describe(self) -> str:
        return f"{self.financial_account.name}: {self.amount:,.2f}"

    def build_lines(self) -> list[LineSpec]:
        account = FinancialAccount.objects.get(pk=self.financial_account_id)
        return [account.line(debit=self.amount), LineSpec("3900", credit=self.amount)]


@register
class Transfer(FinancialDocument):
    """Money moved between two of the farm's own accounts (FR-K4): Dr destination / Cr source.
    Never revenue or expense (rule 8)."""

    doc_type = "TRF"
    editable_fields = ("memo", "doc_date", "from_account", "to_account", "amount")

    from_account = models.ForeignKey(FinancialAccount, on_delete=models.PROTECT, related_name="+")
    to_account = models.ForeignKey(FinancialAccount, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "number"], name="cash_trf_farm_number_uniq"),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="cash_trf_amount_positive"
            ),
            models.CheckConstraint(
                condition=~models.Q(from_account=models.F("to_account")),
                name="cash_trf_different_accounts",
            ),
        ]

    def lock_targets(self) -> LockTargets:
        return _locks(self.from_account_id, self.to_account_id)

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_cash_edit

        apply_cash_edit(self, changes)

    def describe(self) -> str:
        return f"{self.amount:,.2f} from {self.from_account.name} to {self.to_account.name}"

    def build_lines(self) -> list[LineSpec]:
        source = FinancialAccount.objects.get(pk=self.from_account_id)
        target = FinancialAccount.objects.get(pk=self.to_account_id)
        return [target.line(debit=self.amount), source.line(credit=self.amount)]


@register
class CashAdjustment(FinancialDocument):
    """Corrects a difference found by a count (FR-K6), against 5900 Cash Short / Over.
    Over: Dr account / Cr 5900. Short: Dr 5900 / Cr account."""

    class Direction(models.TextChoices):
        OVER = "over", "Cash over"
        SHORT = "short", "Cash short"

    doc_type = "ADJ"
    editable_fields = ("memo", "doc_date", "financial_account", "direction", "amount")

    financial_account = models.ForeignKey(
        FinancialAccount, on_delete=models.PROTECT, related_name="+"
    )
    direction = models.CharField(max_length=5, choices=Direction.choices)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    count = models.ForeignKey(
        "cash.CashCount", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "number"], name="cash_adj_farm_number_uniq"),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="cash_adj_amount_positive"
            ),
            models.CheckConstraint(
                condition=models.Q(direction__in=["over", "short"]), name="cash_adj_direction_valid"
            ),
        ]

    def lock_targets(self) -> LockTargets:
        return _locks(self.financial_account_id)

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_cash_edit

        apply_cash_edit(self, changes)

    def describe(self) -> str:
        return f"{self.financial_account.name}: cash {self.direction} by {self.amount:,.2f}"

    def build_lines(self) -> list[LineSpec]:
        account = FinancialAccount.objects.get(pk=self.financial_account_id)
        if self.direction == self.Direction.OVER:
            return [account.line(debit=self.amount), LineSpec("5900", credit=self.amount)]
        return [LineSpec("5900", debit=self.amount), account.line(credit=self.amount)]


class CashCount(FarmOwned):
    """A physical count of Farm Cash against the books (FR-K5). Posts nothing and, once saved,
    can never be changed or removed (rule 21): it is evidence. The correction is an adjustment."""

    financial_account = models.ForeignKey(
        FinancialAccount, on_delete=models.PROTECT, related_name="counts"
    )
    count_date = models.DateField()
    coins = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    counted_total = models.DecimalField(max_digits=14, decimal_places=2)
    books_total = models.DecimalField(max_digits=14, decimal_places=2)  # the books when counted
    difference = models.DecimalField(max_digits=14, decimal_places=2)  # counted minus books
    memo = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey("accounts.Person", on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(difference=models.F("counted_total") - models.F("books_total")),
                name="cash_count_difference_is_counted_minus_books",
            )
        ]
        indexes = [
            models.Index(
                fields=["farm", "financial_account", "count_date"], name="cash_count_acct_date_idx"
            )
        ]


class CashCountLine(FarmOwned):
    """How many notes of one denomination were counted."""

    count = models.ForeignKey(CashCount, on_delete=models.PROTECT, related_name="lines")
    denomination = models.PositiveIntegerField()
    quantity = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["count", "denomination"], name="cash_countline_count_denom_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="cash_countline_quantity_positive"
            ),
        ]
