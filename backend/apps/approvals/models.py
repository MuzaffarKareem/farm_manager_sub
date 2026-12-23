from __future__ import annotations

import copy
from typing import Any, ClassVar

from django.conf import settings
from django.db import models

from apps.farms.models import FarmOwned
from apps.ledger.services import LineSpec

from .locking import LockTargets


class Status(models.TextChoices):
    PENDING = "pending", "Pending Approval"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    CANCELLED = "cancelled", "Cancelled"
    REVERSED = "reversed", "Reversed"


class FinancialDocument(FarmOwned):
    """Base of every financial document (INV, PAY, ...). Abstract: adds no table itself.

    Created Pending (rule 5); approval is what posts to the ledger.
    """

    doc_type: ClassVar[str]  # prefix, e.g. "INV"
    editable_fields: ClassVar[tuple[str, ...]] = ()  # what may change while pending
    owner_only: ClassVar[bool] = False  # only the Owner may create or edit it (e.g. PRF)
    is_invoice: ClassVar[bool] = False  # an invoice is locked in the invoice step (rule 6)

    number = models.CharField(max_length=30)
    doc_date = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    memo = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_reason = models.CharField(max_length=255, blank=True)
    journal_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reversal_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "number"], name="%(app_label)s_%(class)s_farm_number_uniq"
            )
        ]

    def snapshot(self) -> dict[str, str]:
        """What an audit event records about this document (editable fields; types with lines
        add them). Everything is a string so it fits the JSON audit log."""
        return {name: str(getattr(self, name)) for name in self.editable_fields}

    def apply_edit(self, changes: dict[str, Any]) -> None:
        """Apply an edit to this (locked, pending) document. Types with lines override it."""
        for name, value in changes.items():
            setattr(self, name, value)

    def lock_targets_after(self, changes: dict[str, Any]) -> LockTargets:
        """Lock targets as they WOULD be after the edit (a changed customer locks both, rule 6)."""
        preview = copy.copy(self)
        columns = {f.name: f for f in self._meta.concrete_fields}
        for name, value in changes.items():
            field = columns.get(name)
            if field is None:
                continue
            if field.is_relation:  # an id or an instance: only the id matters for locking
                setattr(preview, field.attname, getattr(value, "pk", value))
            else:
                setattr(preview, name, value)
        return preview.lock_targets()

    def describe(self) -> str:
        """One line telling the Owner what is being approved (shown in the queue)."""
        return self.memo

    def build_lines(self) -> list[LineSpec]:
        """The balanced journal lines this document posts when approved."""
        raise NotImplementedError

    def lock_targets(self) -> LockTargets:
        """Customer/vendor, invoice and financial-account ids this document touches (rule 6).

        Read from the unlocked row; the service locks them in the global order, then re-reads.
        """
        return LockTargets()

    def lock_for_posting(self) -> None:
        """Business re-checks that need the locks. Runs after every lock of lock_targets() is
        held. The default is the overdraft guard (rule 11); overrides call super()."""
        from apps.cash.guard import check_posting

        check_posting(self, self.build_lines())

    def check_can_reverse(self) -> None:
        """Raise ApprovalError if this document may not be reversed now (for example FR-A10).
        Runs under the same locks as approve. The default stops a reversal that would overdraw
        Farm Cash or a bank account (rule 11); overrides call super()."""
        from apps.cash.guard import check_reversal

        check_reversal(self)
