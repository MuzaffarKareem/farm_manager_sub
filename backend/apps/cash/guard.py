"""Rule 11: Farm Cash and every bank account never go negative.

Read straight from a document's own journal lines, so every cash-moving document type (and
every one M5 adds) gets the check without writing it. It runs at approval and at reversal, under
the account locks, so two simultaneous approvals cannot both spend the same money.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from apps.ledger.selectors import financial_account_balance
from apps.ledger.services import LedgerError, LineSpec

from .models import FinancialAccount

ZERO = Decimal("0.00")


def _changes(lines: Iterable[tuple[int | None, Decimal, Decimal]]) -> dict[int, Decimal]:
    change: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for account_id, debit, credit in lines:
        if account_id is not None:
            change[account_id] += debit - credit
    return change


def _check(change: dict[int, Decimal], doc: Any) -> None:
    from apps.approvals.services import Overdraft

    declared = {
        pk
        for model, ids in doc.lock_targets().financial_accounts
        for pk in ids
        if model is FinancialAccount
    }
    for account_id in change:
        if account_id not in declared:  # a programming error, caught the first time it runs
            raise LedgerError(
                f"{doc.doc_type} touches financial account {account_id} without locking it"
            )
    for account in FinancialAccount.objects.filter(pk__in=change).order_by("pk"):
        if not account.holds_cash or change[account.pk] >= 0:
            continue
        balance = financial_account_balance(account.pk)
        if balance + change[account.pk] < 0:
            raise Overdraft(
                f"{account.name} holds {balance:.2f}; this would take out "
                f"{-change[account.pk]:.2f} and leave it below zero"
            )


def check_posting(doc: Any, lines: Iterable[LineSpec]) -> None:
    """Called at approval, after the locks are held."""
    _check(_changes((ln.financial_account_id, ln.debit, ln.credit) for ln in lines), doc)


def check_reversal(doc: Any) -> None:
    """Called at reversal: the mirror entry undoes each line, so the sign flips."""
    entry = doc.journal_entry
    lines = entry.lines.all() if entry is not None else []
    _check(_changes((ln.financial_account_id, ln.credit, ln.debit) for ln in lines), doc)
