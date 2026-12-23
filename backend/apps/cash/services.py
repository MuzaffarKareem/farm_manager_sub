from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from django.db import transaction

from apps.accounts.services import require_member
from apps.approvals import services as approvals
from apps.audit import services as audit
from apps.ledger.selectors import financial_account_balance
from apps.masters.services import MasterError, to_money

from .models import (
    CashAdjustment,
    CashCount,
    CashCountLine,
    CashOpeningBalance,
    FinancialAccount,
    Transfer,
)


class CashError(ValueError):
    pass


def add_bank_account(*, actor: Any, name: Any) -> FinancialAccount:
    require_member(actor)
    text = str(name or "").strip()
    if not text:
        raise CashError("Name is required")
    with transaction.atomic():
        account = FinancialAccount.objects.create(name=text, kind=FinancialAccount.Kind.BANK)
        audit.record(
            actor,
            "financial_account.created",
            "financial_account",
            account.pk,
            after={"name": text},
        )
    return account


def set_active(account: FinancialAccount, *, actor: Any, active: bool) -> FinancialAccount:
    """Farm Cash never deactivates; an account still holding money cannot (FR-K2)."""
    require_member(actor)
    with transaction.atomic():
        locked = FinancialAccount.objects.select_for_update().get(pk=account.pk)
        if not active:
            if locked.kind == FinancialAccount.Kind.FARM_CASH:
                raise CashError("Farm Cash cannot be deactivated")
            if locked.kind == FinancialAccount.Kind.CUSTODY:
                raise CashError("A partner's custody account cannot be deactivated")
            if financial_account_balance(locked.pk) != Decimal("0.00"):
                raise CashError("This account still holds money")
        before = {"is_active": str(locked.is_active)}
        locked.is_active = active
        locked.save()
        audit.record(
            actor,
            "financial_account.activated" if active else "financial_account.deactivated",
            "financial_account",
            locked.pk,
            before,
            {"is_active": str(active)},
        )
    return locked


# --- documents: opening balance, transfer, adjustment (FR-K3, K4, K6) and counts (FR-K5) ---------

DENOMINATIONS = (5000, 1000, 500, 100, 50, 20, 10)  # notes, largest first (FR-K5)


def _amount(value: Any) -> Decimal:
    try:
        amount = to_money(value, "Amount")
    except MasterError as exc:
        raise CashError(str(exc)) from exc
    if amount <= 0:
        raise CashError("Amount must be more than zero")
    return amount


def _active_account(value: Any, *, holds_cash: bool = False) -> FinancialAccount:
    account = FinancialAccount.objects.filter(pk=getattr(value, "pk", value)).first()
    if account is None:
        raise CashError("Unknown account")
    if not account.is_active:
        raise CashError(f"{account.name} is inactive")
    if holds_cash and not account.holds_cash:
        raise CashError("Choose Farm Cash or a bank account")
    return account


def create_opening_balance(
    *, actor: Any, financial_account_id: Any, amount: Any, doc_date: datetime.date, memo: str = ""
) -> CashOpeningBalance:
    with transaction.atomic():
        return approvals.create_document(
            CashOpeningBalance,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            financial_account=_active_account(financial_account_id),
            amount=_amount(amount),
        )


def create_transfer(
    *,
    actor: Any,
    from_account_id: Any,
    to_account_id: Any,
    amount: Any,
    doc_date: datetime.date,
    memo: str = "",
) -> Transfer:
    source, target = _active_account(from_account_id), _active_account(to_account_id)
    if source.pk == target.pk:
        raise CashError("Choose two different accounts")
    with transaction.atomic():
        return approvals.create_document(
            Transfer,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            from_account=source,
            to_account=target,
            amount=_amount(amount),
        )


def create_adjustment(
    *,
    actor: Any,
    financial_account_id: Any,
    direction: Any,
    amount: Any,
    doc_date: datetime.date,
    memo: str = "",
    count_id: Any = None,
) -> CashAdjustment:
    if direction not in (CashAdjustment.Direction.OVER, CashAdjustment.Direction.SHORT):
        raise CashError("Direction must be over or short")
    count = None
    if count_id not in (None, ""):
        count = CashCount.objects.filter(pk=count_id).first()
        if count is None:
            raise CashError("Unknown cash count")
    with transaction.atomic():
        return approvals.create_document(
            CashAdjustment,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            financial_account=_active_account(financial_account_id, holds_cash=True),
            direction=direction,
            amount=_amount(amount),
            count=count,
        )


def apply_cash_edit(doc: Any, changes: dict[str, Any]) -> None:
    """Called by approvals.edit_pending on the locked, pending document."""
    for key, value in changes.items():
        if key in ("memo", "doc_date"):
            setattr(doc, key, value)
        elif key == "amount":
            doc.amount = _amount(value)
        elif key == "direction":
            if value not in (CashAdjustment.Direction.OVER, CashAdjustment.Direction.SHORT):
                raise CashError("Direction must be over or short")
            doc.direction = value
        elif key in ("financial_account", "from_account", "to_account"):
            holds = doc.doc_type == "ADJ"
            setattr(doc, key, _active_account(value, holds_cash=holds))
    if doc.doc_type == "TRF" and doc.from_account_id == doc.to_account_id:
        raise CashError("Choose two different accounts")


def create_count(
    *,
    actor: Any,
    financial_account_id: Any,
    count_date: datetime.date,
    notes: Any,
    coins: Any = None,
    memo: str = "",
) -> CashCount:
    """Save a count of Farm Cash. Posts nothing; never changes afterwards (FR-K5)."""
    require_member(actor)
    account = FinancialAccount.objects.filter(pk=financial_account_id).first()
    if account is None or account.kind != FinancialAccount.Kind.FARM_CASH:
        raise CashError("Only Farm Cash is counted")
    notes = notes or {}
    if not isinstance(notes, dict):
        raise CashError("Notes must be a list of denominations")
    quantities: dict[int, int] = {}
    for key, raw in notes.items():
        text = str(raw).strip()
        if not str(key).isdigit() or (text and not text.isdigit()):
            raise CashError("Notes are whole numbers, zero or more")
        denom, qty = int(key), int(text or 0)
        if denom not in DENOMINATIONS:
            raise CashError(f"{key} is not a note: use {', '.join(map(str, DENOMINATIONS))}")
        if qty:
            quantities[denom] = qty
    coin_total = Decimal("0.00")
    if coins not in (None, ""):
        try:
            coin_total = to_money(coins, "Coins")
        except MasterError as exc:
            raise CashError(str(exc)) from exc
        if coin_total < 0:
            raise CashError("Coins cannot be negative")
    counted = Decimal(sum(d * q for d, q in quantities.items())) + coin_total
    with transaction.atomic():
        books = financial_account_balance(account.pk)
        count = CashCount.objects.create(
            financial_account=account,
            count_date=count_date,
            coins=coin_total,
            counted_total=counted,
            books_total=books,
            difference=counted - books,
            memo=memo.strip(),
            created_by=actor,
        )
        for denom, qty in sorted(quantities.items(), reverse=True):
            CashCountLine.objects.create(count=count, denomination=denom, quantity=qty)
        audit.record(
            actor,
            "cash_count.created",
            "cash_count",
            count.pk,
            after={
                "counted": str(counted),
                "books": str(books),
                "difference": str(counted - books),
            },
        )
    return count
