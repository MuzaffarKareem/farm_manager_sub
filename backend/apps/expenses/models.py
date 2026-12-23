from __future__ import annotations

from typing import Any

from django.db import models

from apps.approvals.locking import LockTargets
from apps.approvals.models import FinancialDocument
from apps.approvals.registry import register
from apps.farms.models import FarmOwned
from apps.ledger.services import LineSpec


class ExpenseHead(FarmOwned):
    """A kind of expense (Feed, Medicine & Vaccines, ...) with its own ledger account (FR-E1).
    Heads are deactivated, never deleted."""

    name = models.CharField(max_length=100)
    account = models.OneToOneField(
        "ledger.Account", on_delete=models.PROTECT, related_name="expense_head"
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "name"], name="expenses_head_farm_name_uniq")
        ]

    def __str__(self) -> str:
        return self.name


def _locks(*, accounts: list[int] | None = None, partners: list[int] | None = None) -> LockTargets:
    from apps.cash.models import FinancialAccount
    from apps.partners.models import Partner

    return LockTargets(
        parties=[(Partner, partners)] if partners else [],
        financial_accounts=[(FinancialAccount, accounts)] if accounts else [],
    )


@register
class Expense(FinancialDocument):
    """Money spent on a head (FR-E2). Dr the head's account, Cr ONE of: Farm Cash or a bank,
    a partner's custody (1300), or "paid personally by partner X" (2200, owed to them)."""

    doc_type = "EXP"
    editable_fields = ("memo", "doc_date", "head", "amount", "financial_account", "paid_by_partner")

    head = models.ForeignKey(ExpenseHead, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    financial_account = models.ForeignKey(
        "cash.FinancialAccount", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    paid_by_partner = models.ForeignKey(
        "partners.Partner", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "number"], name="expenses_exp_farm_number_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="expenses_exp_amount_positive"
            ),
            models.CheckConstraint(  # exactly one way of paying
                condition=models.Q(financial_account__isnull=False, paid_by_partner__isnull=True)
                | models.Q(financial_account__isnull=True, paid_by_partner__isnull=False),
                name="expenses_exp_one_payer",
            ),
        ]
        indexes = [models.Index(fields=["farm", "head", "doc_date"], name="exp_farm_head_date_idx")]

    def lock_targets(self) -> LockTargets:
        accounts = [self.financial_account_id] if self.financial_account_id else None
        partners = [self.paid_by_partner_id] if self.paid_by_partner_id else None
        return _locks(accounts=accounts, partners=partners)

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_expense_edit

        apply_expense_edit(self, changes)

    def describe(self) -> str:
        if self.paid_by_partner is not None:
            who = f"paid by {self.paid_by_partner.name}"
        else:
            who = f"from {self.financial_account.name}" if self.financial_account else ""
        return f"{self.head.name}: {self.amount:,.2f} {who}"

    def build_lines(self) -> list[LineSpec]:
        debit = LineSpec(self.head.account.code, debit=self.amount)
        if self.paid_by_partner_id:
            return [debit, LineSpec("2200", credit=self.amount, partner_id=self.paid_by_partner_id)]
        from apps.cash.models import FinancialAccount

        account = FinancialAccount.objects.get(pk=self.financial_account_id)
        return [debit, account.line(credit=self.amount)]


@register
class Reimbursement(FinancialDocument):
    """Paying a partner back what the farm owes them (FR-E3): Dr 2200 / Cr cash or bank.
    NEVER an expense. A running balance: paying more than owed leaves 2200 negative, flagged."""

    doc_type = "RMB"
    editable_fields = ("memo", "doc_date", "partner", "financial_account", "amount")

    partner = models.ForeignKey("partners.Partner", on_delete=models.PROTECT, related_name="+")
    financial_account = models.ForeignKey(
        "cash.FinancialAccount", on_delete=models.PROTECT, related_name="+"
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "number"], name="expenses_rmb_farm_number_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="expenses_rmb_amount_positive"
            ),
        ]

    def lock_targets(self) -> LockTargets:
        return _locks(accounts=[self.financial_account_id], partners=[self.partner_id])

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_reimbursement_edit

        apply_reimbursement_edit(self, changes)

    def describe(self) -> str:
        return f"{self.partner.name}: {self.amount:,.2f} from {self.financial_account.name}"

    def build_lines(self) -> list[LineSpec]:
        from apps.cash.models import FinancialAccount

        account = FinancialAccount.objects.get(pk=self.financial_account_id)
        return [
            LineSpec("2200", debit=self.amount, partner_id=self.partner_id),
            account.line(credit=self.amount),
        ]


@register
class MoneyIn(FinancialDocument):
    """Money that is not from a customer (FR-K7). Into Farm Cash, a bank or custody, with a
    required memo. Returned on an expense: Dr money / Cr that head. Otherwise Cr 4900."""

    doc_type = "MIN"
    editable_fields = ("memo", "doc_date", "financial_account", "amount", "head")

    financial_account = models.ForeignKey(
        "cash.FinancialAccount", on_delete=models.PROTECT, related_name="+"
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    head = models.ForeignKey(
        ExpenseHead, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )  # set: money returned on this expense head; empty: other income

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "number"], name="expenses_min_farm_number_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="expenses_min_amount_positive"
            ),
            models.CheckConstraint(condition=~models.Q(memo=""), name="expenses_min_memo_required"),
        ]

    def lock_targets(self) -> LockTargets:
        return _locks(accounts=[self.financial_account_id])

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_money_in_edit

        apply_money_in_edit(self, changes)

    def describe(self) -> str:
        what = f"returned on {self.head.name}" if self.head else "other income"
        return f"{self.amount:,.2f} into {self.financial_account.name} ({what})"

    def build_lines(self) -> list[LineSpec]:
        from apps.cash.models import FinancialAccount

        account = FinancialAccount.objects.get(pk=self.financial_account_id)
        credit = LineSpec(self.head.account.code if self.head else "4900", credit=self.amount)
        return [account.line(debit=self.amount), credit]
