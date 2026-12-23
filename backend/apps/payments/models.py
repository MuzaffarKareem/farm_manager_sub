from __future__ import annotations

from typing import Any

from django.db import models

from apps.approvals.locking import LockTargets
from apps.approvals.models import FinancialDocument
from apps.approvals.registry import register
from apps.cash.models import FinancialAccount
from apps.ledger.services import LineSpec
from apps.masters.models import Customer
from apps.sales.models import Invoice


@register
class Payment(FinancialDocument):
    """Money received from a customer into Farm Cash or a bank account (FR-P1).

    Posts Dr 1010/1020 (the account) / Cr 1200 (the customer). It is not tied to one invoice:
    FIFO decides what it settles. ``invoice`` only records which invoice form it was typed on.
    """

    doc_type = "PAY"
    editable_fields = ("memo", "doc_date", "customer", "financial_account", "amount")

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="+")
    financial_account = models.ForeignKey(
        FinancialAccount, on_delete=models.PROTECT, related_name="+"
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    invoice = models.ForeignKey(
        Invoice, null=True, blank=True, on_delete=models.PROTECT, related_name="payments"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "number"], name="payments_payment_farm_number_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="payments_amount_positive"
            ),
        ]
        indexes = [
            models.Index(fields=["farm", "customer", "doc_date"], name="pay_farm_cust_date_idx")
        ]

    def lock_targets(self) -> LockTargets:
        return LockTargets(
            parties=[(Customer, [self.customer_id])],
            financial_accounts=[(FinancialAccount, [self.financial_account_id])],
        )

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_payment_edit

        apply_payment_edit(self, changes)

    def describe(self) -> str:
        return f"{self.customer.name}: {self.amount:,.2f} into {self.financial_account.name}"

    def build_lines(self) -> list[LineSpec]:
        account = FinancialAccount.objects.get(pk=self.financial_account_id)
        return [
            account.line(debit=self.amount),
            LineSpec("1200", credit=self.amount, customer_id=self.customer_id),
        ]


@register
class CustomerRefund(FinancialDocument):
    """Paying a customer's credit back (FR-P5): Dr 1200 (customer) / Cr cash, bank or custody.
    Never more than the customer's credit (checked at creation and again at approval under the
    customer lock)."""

    doc_type = "RFD"
    editable_fields = ("memo", "doc_date", "customer", "financial_account", "amount")

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="+")
    financial_account = models.ForeignKey(
        FinancialAccount, on_delete=models.PROTECT, related_name="+"
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "number"], name="payments_refund_farm_number_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="payments_refund_amount_positive"
            ),
        ]

    def lock_targets(self) -> LockTargets:
        return LockTargets(
            parties=[(Customer, [self.customer_id])],
            financial_accounts=[(FinancialAccount, [self.financial_account_id])],
        )

    def apply_edit(self, changes: dict[str, Any]) -> None:
        from .services import apply_refund_edit

        apply_refund_edit(self, changes)

    def lock_for_posting(self) -> None:
        from .services import check_refund_within_credit

        check_refund_within_credit(self)
        super().lock_for_posting()

    def describe(self) -> str:
        return f"{self.customer.name}: refund {self.amount:,.2f} from {self.financial_account.name}"

    def build_lines(self) -> list[LineSpec]:
        account = FinancialAccount.objects.get(pk=self.financial_account_id)
        return [
            LineSpec("1200", debit=self.amount, customer_id=self.customer_id),
            account.line(credit=self.amount),
        ]
