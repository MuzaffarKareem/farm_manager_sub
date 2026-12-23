from django.db import models

from apps.approvals.locking import LockTargets
from apps.approvals.models import FinancialDocument
from apps.approvals.registry import register
from apps.farms.models import FarmOwned
from apps.ledger.services import LineSpec


class Probe(FarmOwned):
    """Throwaway farm table: proves the tenancy machinery before real models exist."""

    name = models.CharField(max_length=50)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "name"], name="probe_farm_name_uniq")
        ]


class ProbeParty(FarmOwned):
    """Test-only stand-in for a customer/vendor: proves the lock order of rule 6."""

    name = models.CharField(max_length=50)


@register
class ProbeDocument(FinancialDocument):
    """Test-only document type "TST": Dr 1200 / Cr 4000. Proves approvals before real types."""

    doc_type = "TST"
    editable_fields = ("memo", "amount", "doc_date", "party")

    amount = models.DecimalField(max_digits=14, decimal_places=2)
    fail_on_post = models.BooleanField(default=False)
    party = models.ForeignKey(
        ProbeParty, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    def lock_targets(self) -> LockTargets:
        parties = [(ProbeParty, [self.party_id])] if self.party_id else []
        return LockTargets(parties=parties)

    def build_lines(self) -> list[LineSpec]:
        if self.fail_on_post:
            raise RuntimeError("posting failed on purpose")
        return [LineSpec("5000", debit=self.amount), LineSpec("4000", credit=self.amount)]
