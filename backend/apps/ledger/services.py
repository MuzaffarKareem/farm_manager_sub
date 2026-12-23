"""The ONLY writer of JournalEntry and JournalLine (rule 2). Everything here runs in the
caller's transaction; the deferred trigger re-checks balance at COMMIT (rule 3)."""

from __future__ import annotations

import datetime
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.db import IntegrityError, transaction

from apps.core.money import ZERO
from apps.core.numbering import next_document_number
from apps.farms.context import require_farm_id

from .models import Account, JournalEntry, JournalLine


class LedgerError(ValueError):
    """A posting broke a ledger rule."""


# Which account carries which kind of party. Extended by later milestones (partners, vendors).
PARTY_RULES: dict[str, str] = {
    "1200": "customer",
    "1010": "farm_cash",
    "1020": "bank",
    "1300": "custody",  # a partner's custody account AND that partner
    "2200": "partner",
    "3100": "partner",
    "2100": "vendor",
}


@dataclass(frozen=True)
class LineSpec:
    account_code: str
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    customer_id: int | None = None
    financial_account_id: int | None = None
    partner_id: int | None = None
    vendor_id: int | None = None


def _validate(lines: Sequence[LineSpec]) -> None:
    if len(lines) < 2:
        raise LedgerError("An entry needs at least two lines")
    for line in lines:
        for value in (line.debit, line.credit):
            if not isinstance(value, Decimal):
                raise LedgerError("Amounts must be Decimal, never floats")
            if value != value.quantize(Decimal("0.01")):
                raise LedgerError("Amounts have at most 2 decimal places")
        one_side = (line.debit > 0 and line.credit == 0) or (line.credit > 0 and line.debit == 0)
        if not one_side:
            raise LedgerError("Each line needs exactly one positive side (debit or credit)")
    total_debit = sum((ln.debit for ln in lines), ZERO)
    total_credit = sum((ln.credit for ln in lines), ZERO)
    if total_debit != total_credit:
        raise LedgerError(f"Entry is not balanced: debit {total_debit}, credit {total_credit}")


_EXPECTED: dict[str | None, set[str]] = {
    "customer": {"customer"},
    "farm_cash": {"financial_account"},
    "bank": {"financial_account"},
    "custody": {"financial_account", "partner"},
    "partner": {"partner"},
    "vendor": {"vendor"},
    None: set(),
}


def _check_parties(lines: Sequence[LineSpec]) -> None:
    """Which party each account takes (PARTY_RULES); nothing else may carry one (FR-T6)."""
    from django.apps import apps

    customers = apps.get_model("masters", "Customer")
    accounts = apps.get_model("cash", "FinancialAccount")
    partners = apps.get_model("partners", "Partner")
    vendors = apps.get_model("purchases", "Vendor")
    for line in lines:
        rule = PARTY_RULES.get(line.account_code)
        code = line.account_code
        given = {
            name
            for name, value in (
                ("customer", line.customer_id),
                ("financial_account", line.financial_account_id),
                ("partner", line.partner_id),
                ("vendor", line.vendor_id),
            )
            if value is not None
        }
        if given != _EXPECTED[rule]:
            wants = " and ".join(sorted(_EXPECTED[rule])).replace("_", " ")
            raise LedgerError(
                f"Account {code} needs {wants}, and only that"
                if wants
                else f"Account {code} takes no customer, partner, vendor or financial account"
            )
        if rule == "customer":
            if not customers.objects.filter(pk=line.customer_id).exists():
                raise LedgerError("Unknown customer")
        elif rule in ("farm_cash", "bank"):
            kind = (
                accounts.objects.filter(pk=line.financial_account_id)
                .values_list("kind", flat=True)
                .first()
            )
            if kind != rule:
                raise LedgerError(f"Account {code} does not match that financial account")
        elif rule == "custody":
            owner = accounts.objects.filter(
                pk=line.financial_account_id, kind="custody"
            ).values_list("partner_id", flat=True)
            if not owner or owner[0] != line.partner_id:
                raise LedgerError("That custody account does not belong to that partner")
        elif rule == "partner":
            if not partners.objects.filter(pk=line.partner_id).exists():
                raise LedgerError("Unknown partner")
        elif rule == "vendor":
            if not vendors.objects.filter(pk=line.vendor_id).exists():
                raise LedgerError("Unknown vendor")


def post_entry(
    *,
    date: datetime.date,
    memo: str,
    lines: Sequence[LineSpec],
    source_type: str = "",
    source_id: int | None = None,
    created_by: Any = None,
    reverses: JournalEntry | None = None,
    reason: str = "",
) -> JournalEntry:
    """Write one balanced entry in the current farm. Checked here, again by the database."""
    require_farm_id()
    _validate(lines)
    codes = {ln.account_code for ln in lines}
    accounts = {a.code: a for a in Account.objects.filter(code__in=codes)}
    for code in codes:
        account = accounts.get(code)
        if account is None:
            raise LedgerError(f"Unknown account {code}")
        if not account.is_active:
            raise LedgerError(f"Account {code} is inactive")
    _check_parties(lines)
    with transaction.atomic():
        entry = JournalEntry.objects.create(
            number=next_document_number("JE", date),
            date=date,
            memo=memo,
            source_type=source_type,
            source_id=source_id,
            reverses=reverses,
            reason=reason,
            created_by=created_by if getattr(created_by, "pk", None) else None,
        )
        for line in lines:
            JournalLine.objects.create(
                entry=entry,
                account=accounts[line.account_code],
                debit=line.debit,
                credit=line.credit,
                customer_id=line.customer_id,
                financial_account_id=line.financial_account_id,
                partner_id=line.partner_id,
                vendor_id=line.vendor_id,
            )
    return entry


def reverse_entry(
    entry: JournalEntry,
    *,
    reason: str,
    date: datetime.date | None = None,
    created_by: Any = None,
) -> JournalEntry:
    """Post the mirror image of ``entry``. An entry is reversed once; a reversal never."""
    if not reason.strip():
        raise LedgerError("A reversal needs a reason")
    if entry.reverses_id is not None:
        raise LedgerError("A reversal cannot be reversed")
    if JournalEntry.objects.filter(reverses=entry).exists():
        raise LedgerError("This entry was already reversed")
    mirror = [
        LineSpec(
            ln.account.code,
            debit=ln.credit,
            credit=ln.debit,
            customer_id=ln.customer_id,
            financial_account_id=ln.financial_account_id,
            partner_id=ln.partner_id,
            vendor_id=ln.vendor_id,
        )
        for ln in entry.lines.select_related("account")
    ]
    try:
        with transaction.atomic():
            return post_entry(
                date=date or entry.date,
                memo=f"Reversal of {entry.number}",
                lines=mirror,
                source_type=entry.source_type,
                source_id=entry.source_id,
                created_by=created_by,
                reverses=entry,
                reason=reason.strip(),
            )
    except IntegrityError as exc:  # two simultaneous reversals: UNIQUE(reverses) lets one win
        raise LedgerError("This entry was already reversed") from exc


def create_account(code: str, name: str) -> Account:
    """Add an account to the current farm's chart (for example an expense head's account)."""
    require_farm_id()
    if not code.strip() or not name.strip():
        raise LedgerError("An account needs a code and a name")
    if Account.objects.filter(code=code).exists():
        raise LedgerError(f"Account {code} already exists")
    return Account.objects.create(code=code.strip(), name=name.strip())
