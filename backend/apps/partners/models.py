from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import models

from apps.approvals.locking import LockTargets
from apps.approvals.models import FinancialDocument
from apps.approvals.registry import register
from apps.farms.models import FarmOwned
from apps.ledger.services import LineSpec


class Partner(FarmOwned):
    """A partner of the farm (FR-PT1). Never deleted; deactivated only when all balances are nil.

    Three balances are kept apart: custody (1300), owed to the partner (2200) and
    profit/drawings (3100) (rule 9).
    """

    name = models.CharField(max_length=100)
    phone = models.CharField(max_length=30, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)
    # The partner's own login, if any. Set from the users screen in M7.
    membership = models.OneToOneField(
        "accounts.Membership", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "name"], name="partners_farm_name_uniq")
        ]

    def __str__(self) -> str:
        return self.name


class PartnerShare(FarmOwned):
    """A partner's share in percent from a date; older rows are kept as history (FR-PT3)."""

    partner = models.ForeignKey(Partner, on_delete=models.PROTECT, related_name="shares")
    percent = models.DecimalField(max_digits=5, decimal_places=2)
    effective_from = models.DateField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["partner", "effective_from"], name="partners_share_partner_date_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(percent__gte=0, percent__lte=100), name="partners_share_0_to_100"
            ),
        ]


@register
class ProfitAllocation(FinancialDocument):
    """The Owner's manual split of profit between partners (FR-PT5): Dr 3200 / Cr 3100 per
    partner. No cash moves and the system calculates no profit; the lines ARE the total."""

    doc_type = "PRF"
    owner_only = True
    editable_fields = ("memo", "doc_date", "lines")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "number"], name="partners_prf_farm_number_uniq")
        ]

    @property
    def total(self) -> Decimal:
        return sum((ln.amount for ln in self.lines.all()), Decimal("0.00"))

    def lock_targets(self) -> LockTargets:
        ids = list(self.lines.values_list("partner_id", flat=True))
        return LockTargets(parties=[(Partner, ids)] if ids else [])

    def snapshot(self) -> dict[str, str]:
        data = {name: str(getattr(self, name)) for name in ("memo", "doc_date")}
        data["lines"] = "; ".join(
            f"{ln.partner.name} {ln.amount:.2f}"
            for ln in self.lines.select_related("partner").order_by("partner__name")
        )
        return data

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_allocation_edit

        apply_allocation_edit(self, changes)

    def describe(self) -> str:
        parts = ", ".join(
            f"{ln.partner.name} {ln.amount:,.2f}"
            for ln in self.lines.select_related("partner").order_by("partner__name")
        )
        return f"Profit {self.total:,.2f}: {parts}"

    def build_lines(self) -> list[LineSpec]:
        lines = list(self.lines.order_by("partner_id"))
        out = [LineSpec("3200", debit=sum((ln.amount for ln in lines), Decimal("0.00")))]
        out += [LineSpec("3100", credit=ln.amount, partner_id=ln.partner_id) for ln in lines]
        return out


class ProfitAllocationLine(FarmOwned):
    allocation = models.ForeignKey(ProfitAllocation, on_delete=models.CASCADE, related_name="lines")
    partner = models.ForeignKey(Partner, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["allocation", "partner"], name="partners_prfline_alloc_partner_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="partners_prfline_amount_positive"
            ),
        ]


@register
class Withdrawal(FinancialDocument):
    """A partner takes money out (FR-PT6): Dr 3100 / Cr Farm Cash, a bank or the partner's own
    custody. Never an expense (rule 8). Drawings may go negative (flagged), cash may not."""

    doc_type = "WDR"
    editable_fields = ("memo", "doc_date", "partner", "financial_account", "amount")

    partner = models.ForeignKey(Partner, on_delete=models.PROTECT, related_name="+")
    financial_account = models.ForeignKey(
        "cash.FinancialAccount", on_delete=models.PROTECT, related_name="+"
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "number"], name="partners_wdr_farm_number_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="partners_wdr_amount_positive"
            ),
        ]

    def lock_targets(self) -> LockTargets:
        from apps.cash.models import FinancialAccount

        return LockTargets(
            parties=[(Partner, [self.partner_id])],
            financial_accounts=[(FinancialAccount, [self.financial_account_id])],
        )

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_withdrawal_edit

        apply_withdrawal_edit(self, changes)

    def describe(self) -> str:
        return f"{self.partner.name}: {self.amount:,.2f} from {self.financial_account.name}"

    def build_lines(self) -> list[LineSpec]:
        from apps.cash.models import FinancialAccount

        account = FinancialAccount.objects.get(pk=self.financial_account_id)
        return [
            LineSpec("3100", debit=self.amount, partner_id=self.partner_id),
            account.line(credit=self.amount),
        ]
