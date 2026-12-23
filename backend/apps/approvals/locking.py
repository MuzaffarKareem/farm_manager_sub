"""Rule 6: lock in ONE global order so two postings can never deadlock.

1. customers or vendors (by id)   2. invoices (by id)   3. the document row, if it is not an
invoice   4. financial accounts (by id).  Every service (approve, reverse, cancel, edit) uses it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

# (model class, ids). The model must use the scoped manager (farm-filtered).
Targets = Sequence[tuple[Any, Sequence[int]]]


@dataclass(frozen=True)
class LockTargets:
    """What a document touches, read from its unlocked row."""

    parties: Targets = field(default_factory=tuple)  # customers / vendors
    invoices: Targets = field(default_factory=tuple)
    financial_accounts: Targets = field(default_factory=tuple)

    def merged(self, other: LockTargets) -> LockTargets:
        def union(a: Targets, b: Targets) -> Targets:
            by_model: dict[Any, set[int]] = {}
            for model, ids in (*a, *b):
                by_model.setdefault(model, set()).update(ids)
            return tuple((m, sorted(ids)) for m, ids in by_model.items())

        return LockTargets(
            parties=union(self.parties, other.parties),
            invoices=union(self.invoices, other.invoices),
            financial_accounts=union(self.financial_accounts, other.financial_accounts),
        )


def lock_rows(targets: Targets) -> None:
    for model, ids in targets:
        # Evaluated: the rows are locked ascending by id; missing ids are simply not locked.
        list(model.objects.select_for_update().filter(pk__in=sorted(set(ids))).order_by("pk"))
