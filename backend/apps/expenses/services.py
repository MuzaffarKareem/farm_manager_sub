from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from django.db import transaction

from apps.accounts.services import require_member
from apps.approvals import services as approvals
from apps.audit import services as audit
from apps.cash.models import FinancialAccount
from apps.ledger import services as ledger
from apps.ledger.models import Account
from apps.masters.services import MasterError, to_money
from apps.partners.models import Partner

from .models import Expense, ExpenseHead, MoneyIn, Reimbursement

CODES = [str(n) for n in range(5010, 5800, 10)]  # 5800 and 5900 belong to other accounts


class ExpenseError(ValueError):
    pass


def next_head_code() -> str:
    used = set(Account.objects.values_list("code", flat=True))
    for code in CODES:
        if code not in used:
            return code
    raise ExpenseError("No expense account numbers are left")


def ensure_head(name: str) -> ExpenseHead:
    """Create the head and its account if the farm does not have it yet (idempotent)."""
    existing = ExpenseHead.objects.filter(name=name).first()
    if existing:
        return existing
    with transaction.atomic():
        account = ledger.create_account(next_head_code(), name)
        return ExpenseHead.objects.create(name=name, account=account)


def create_head(*, actor: Any, name: Any) -> ExpenseHead:
    require_member(actor)
    text = str(name or "").strip()
    if not text:
        raise ExpenseError("Name is required")
    if ExpenseHead.objects.filter(name__iexact=text).exists():
        raise ExpenseError(f"There is already an expense head called {text}")
    with transaction.atomic():
        head = ensure_head(text)
        audit.record(
            actor,
            "expense_head.created",
            "expense_head",
            head.pk,
            after={"name": text, "account": head.account.code},
        )
    return head


def set_head_active(head: ExpenseHead, *, actor: Any, active: bool) -> ExpenseHead:
    require_member(actor)
    with transaction.atomic():
        locked = ExpenseHead.objects.select_for_update().get(pk=head.pk)
        before = {"is_active": str(locked.is_active)}
        locked.is_active = active
        locked.save()
        # the ledger refuses new postings to an inactive account, so keep them in step
        Account.objects.filter(pk=locked.account_id).update(is_active=active)
        audit.record(
            actor,
            "expense_head.activated" if active else "expense_head.deactivated",
            "expense_head",
            locked.pk,
            before,
            {"is_active": str(active)},
        )
    return locked


# --- documents: expense, reimbursement, money in (FR-E2, FR-E3, FR-K7) -------------------------


def _amount(value: Any) -> Decimal:
    try:
        amount = to_money(value, "Amount")
    except MasterError as exc:
        raise ExpenseError(str(exc)) from exc
    if amount <= 0:
        raise ExpenseError("Amount must be more than zero")
    return amount


def _head(value: Any) -> ExpenseHead:
    head = ExpenseHead.objects.filter(pk=getattr(value, "pk", value)).first()
    if head is None:
        raise ExpenseError("Unknown expense head")
    if not head.is_active:
        raise ExpenseError(f"{head.name} is inactive")
    return head


def _account(value: Any, *, holds_cash: bool = False) -> FinancialAccount:
    account = FinancialAccount.objects.filter(pk=getattr(value, "pk", value)).first()
    if account is None:
        raise ExpenseError("Unknown account")
    if not account.is_active:
        raise ExpenseError(f"{account.name} is inactive")
    if holds_cash and not account.holds_cash:
        raise ExpenseError("Choose Farm Cash or a bank account")
    return account


def _partner(value: Any) -> Partner:
    partner = Partner.objects.filter(pk=getattr(value, "pk", value)).first()
    if partner is None:
        raise ExpenseError("Unknown partner")
    if not partner.is_active:
        raise ExpenseError(f"{partner.name} is inactive")
    return partner


def _blank(value: Any) -> bool:
    return value in (None, "")


def _payer(account_id: Any, partner_id: Any) -> dict[str, Any]:
    """Exactly one of: an account (cash, bank or custody) or a partner who paid personally."""
    if _blank(account_id) == _blank(partner_id):
        raise ExpenseError(
            "Choose how it was paid: from an account, or paid personally by a partner"
        )
    if not _blank(account_id):
        return {"financial_account": _account(account_id), "paid_by_partner": None}
    return {"financial_account": None, "paid_by_partner": _partner(partner_id)}


def create_expense(
    *,
    actor: Any,
    head_id: Any,
    amount: Any,
    doc_date: datetime.date,
    memo: str = "",
    financial_account_id: Any = None,
    paid_by_partner_id: Any = None,
) -> Expense:
    with transaction.atomic():
        return approvals.create_document(
            Expense,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            head=_head(head_id),
            amount=_amount(amount),
            **_payer(financial_account_id, paid_by_partner_id),
        )


def apply_expense_edit(doc: Expense, changes: dict[str, Any]) -> None:
    for key in ("memo", "doc_date"):
        if key in changes:
            setattr(doc, key, changes[key])
    if "head" in changes:
        doc.head = _head(changes["head"])
    if "amount" in changes:
        doc.amount = _amount(changes["amount"])
    if "financial_account" in changes or "paid_by_partner" in changes:
        # an edit names the new way of paying; the other way is cleared
        account = changes.get("financial_account")
        partner = changes.get("paid_by_partner")
        payer = _payer(
            getattr(account, "pk", account) if "financial_account" in changes else None,
            getattr(partner, "pk", partner) if "paid_by_partner" in changes else None,
        )
        doc.financial_account = payer["financial_account"]
        doc.paid_by_partner = payer["paid_by_partner"]


def create_reimbursement(
    *,
    actor: Any,
    partner_id: Any,
    financial_account_id: Any,
    amount: Any,
    doc_date: datetime.date,
    memo: str = "",
) -> Reimbursement:
    with transaction.atomic():
        return approvals.create_document(
            Reimbursement,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            partner=_partner(partner_id),
            financial_account=_account(financial_account_id, holds_cash=True),
            amount=_amount(amount),
        )


def apply_reimbursement_edit(doc: Reimbursement, changes: dict[str, Any]) -> None:
    for key in ("memo", "doc_date"):
        if key in changes:
            setattr(doc, key, changes[key])
    if "partner" in changes:
        doc.partner = _partner(changes["partner"])
    if "financial_account" in changes:
        doc.financial_account = _account(changes["financial_account"], holds_cash=True)
    if "amount" in changes:
        doc.amount = _amount(changes["amount"])


def create_money_in(
    *,
    actor: Any,
    financial_account_id: Any,
    amount: Any,
    doc_date: datetime.date,
    memo: Any,
    head_id: Any = None,
) -> MoneyIn:
    text = str(memo or "").strip()
    if not text:
        raise ExpenseError("A note is required: say where the money came from")
    with transaction.atomic():
        return approvals.create_document(
            MoneyIn,
            actor=actor,
            doc_date=doc_date,
            memo=text,
            financial_account=_account(financial_account_id),
            amount=_amount(amount),
            head=None if _blank(head_id) else _head(head_id),
        )


def apply_money_in_edit(doc: MoneyIn, changes: dict[str, Any]) -> None:
    if "memo" in changes:
        text = str(changes["memo"] or "").strip()
        if not text:
            raise ExpenseError("A note is required: say where the money came from")
        doc.memo = text
    if "doc_date" in changes:
        doc.doc_date = changes["doc_date"]
    if "financial_account" in changes:
        doc.financial_account = _account(changes["financial_account"])
    if "amount" in changes:
        doc.amount = _amount(changes["amount"])
    if "head" in changes:
        value = changes["head"]
        doc.head = None if _blank(value) else _head(value)
