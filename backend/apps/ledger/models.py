from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.farms.models import FarmOwned


class Account(FarmOwned):
    """Chart of accounts. Codes are unique per farm (FR-T14, FR-L1)."""

    code = models.CharField(max_length=10)
    name = models.CharField(max_length=100)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "code"], name="ledger_account_farm_code_uniq")
        ]
        ordering = ["code"]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"


class JournalEntry(FarmOwned):
    """One balanced posting. Append-only: never edited or deleted (rule 4)."""

    number = models.CharField(max_length=30)
    date = models.DateField()
    memo = models.CharField(max_length=255, blank=True)
    source_type = models.CharField(max_length=5, blank=True)
    source_id = models.BigIntegerField(null=True, blank=True)
    # A reversal points at the entry it undoes. UNIQUE: an entry is reversed once.
    reverses = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversal"
    )
    reason = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "number"], name="ledger_entry_farm_number_uniq")
        ]
        indexes = [models.Index(fields=["farm", "date"], name="ledger_entry_farm_date_idx")]


class JournalLine(FarmOwned):
    entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="lines")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="lines")
    debit = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    credit = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    # Who the line is for. Which account needs which is enforced by PARTY_RULES in services.
    customer = models.ForeignKey(
        "masters.Customer", null=True, blank=True, on_delete=models.PROTECT, related_name="lines"
    )
    partner = models.ForeignKey(
        "partners.Partner", null=True, blank=True, on_delete=models.PROTECT, related_name="lines"
    )
    financial_account = models.ForeignKey(
        "cash.FinancialAccount",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="lines",
    )
    vendor = models.ForeignKey(
        "purchases.Vendor", null=True, blank=True, on_delete=models.PROTECT, related_name="lines"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(debit__gt=0, credit=0) | models.Q(credit__gt=0, debit=0)),
                name="ledger_line_one_positive_side",
            )
        ]
        indexes = [
            models.Index(fields=["farm", "account"], name="ledger_line_farm_account_idx"),
            models.Index(fields=["farm", "customer"], name="ledger_line_farm_customer_idx"),
            models.Index(fields=["farm", "financial_account"], name="ledger_line_farm_facct_idx"),
            models.Index(fields=["farm", "vendor"], name="ledger_line_farm_vendor_idx"),
            models.Index(fields=["farm", "partner"], name="ledger_line_farm_partner_idx"),
        ]
