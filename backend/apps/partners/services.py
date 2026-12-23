"""Partners, custody accounts and shares (FR-PT1..PT3)."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.db.models import Sum

from apps.accounts.services import require_member
from apps.approvals import services as approvals
from apps.audit import services as audit
from apps.cash.models import FinancialAccount
from apps.ledger.models import JournalLine
from apps.masters.services import MasterError, to_money

from .models import Partner, PartnerShare, ProfitAllocation, ProfitAllocationLine, Withdrawal

ZERO = Decimal("0.00")
HUNDRED = Decimal("100.00")


class PartnerError(ValueError):
    pass


def custody_name(name: str) -> str:
    return f"Custody: {name}"


def create_partner(*, actor: Any, name: Any, phone: str = "", notes: str = "") -> Partner:
    """A partner always gets a custody account (FR-PT4)."""
    require_member(actor)
    text = str(name or "").strip()
    if not text:
        raise PartnerError("Name is required")
    if Partner.objects.filter(name__iexact=text).exists():
        raise PartnerError(f"There is already a partner called {text}")
    with transaction.atomic():
        partner = Partner.objects.create(name=text, phone=phone.strip(), notes=notes.strip())
        FinancialAccount.objects.create(
            name=custody_name(text), kind=FinancialAccount.Kind.CUSTODY, partner=partner
        )
        audit.record(actor, "partner.created", "partner", partner.pk, after={"name": text})
    return partner


def update_partner(partner: Partner, *, actor: Any, **fields: Any) -> Partner:
    require_member(actor)
    unknown = set(fields) - {"name", "phone", "notes"}
    if unknown:
        raise PartnerError(f"Cannot change: {', '.join(sorted(unknown))}")
    with transaction.atomic():
        locked = Partner.objects.select_for_update().get(pk=partner.pk)
        before, after = {}, {}
        for key, value in fields.items():
            text = str(value or "").strip()
            if key == "name":
                if not text:
                    raise PartnerError("Name is required")
                if Partner.objects.filter(name__iexact=text).exclude(pk=locked.pk).exists():
                    raise PartnerError(f"There is already a partner called {text}")
            if getattr(locked, key) != text:
                before[key], after[key] = getattr(locked, key), text
                setattr(locked, key, text)
        locked.save()
        if "name" in after:
            FinancialAccount.objects.filter(partner=locked).update(name=custody_name(locked.name))
        if after:
            audit.record(actor, "partner.updated", "partner", locked.pk, before, after)
    return locked


def balances(partner_id: int) -> dict[str, Decimal]:
    """Custody (1300), owed to the partner (2200, credit positive) and profit/drawings
    (3100, credit positive = profit allocated, negative = drawings), never merged (rule 9)."""

    def net(code: str) -> tuple[Decimal, Decimal]:
        t = JournalLine.objects.filter(partner_id=partner_id, account__code=code).aggregate(
            d=Sum("debit"), c=Sum("credit")
        )
        return t["d"] or ZERO, t["c"] or ZERO

    d1300, c1300 = net("1300")
    d2200, c2200 = net("2200")
    d3100, c3100 = net("3100")
    return {
        "custody": d1300 - c1300,  # money the partner holds for the farm; negative: farm owes
        "payable": c2200 - d2200,  # owed to the partner; negative: overpaid
        "profit": c3100 - d3100,  # allocated profit less withdrawals; negative: over-drawn
    }


def set_active(partner: Partner, *, actor: Any, active: bool) -> Partner:
    """Partners are never deleted; one can be made inactive only when all three balances are nil."""
    require_member(actor)
    with transaction.atomic():
        locked = Partner.objects.select_for_update().get(pk=partner.pk)
        if not active and any(v != ZERO for v in balances(locked.pk).values()):
            raise PartnerError("This partner still has a balance")
        before = {"is_active": str(locked.is_active)}
        locked.is_active = active
        locked.save()
        audit.record(
            actor,
            "partner.activated" if active else "partner.deactivated",
            "partner",
            locked.pk,
            before,
            {"is_active": str(active)},
        )
    return locked


def set_shares(
    *, actor: Any, effective_from: datetime.date, percents: dict[int, Any]
) -> list[PartnerShare]:
    """Replace the share schedule from a date. Every active partner must be listed and the
    percents must add up to 100 (FR-PT3). Earlier schedules stay as history."""
    require_member(actor)
    parsed: dict[int, Decimal] = {}
    for pid, raw in percents.items():
        try:
            value = Decimal(str(raw))
        except Exception as exc:
            raise PartnerError("Shares must be numbers") from exc
        if value != value.quantize(Decimal("0.01")) or value < 0 or value > 100:
            raise PartnerError("A share is between 0 and 100 with at most 2 decimals")
        parsed[int(pid)] = value
    with transaction.atomic():
        active = set(Partner.objects.filter(is_active=True).values_list("pk", flat=True))
        if set(parsed) != active:
            raise PartnerError("List every active partner, and only active partners")
        if sum(parsed.values(), ZERO) != HUNDRED:
            raise PartnerError("Shares must add up to 100")
        PartnerShare.objects.filter(effective_from=effective_from).delete()
        rows = [
            PartnerShare.objects.create(partner_id=pid, percent=v, effective_from=effective_from)
            for pid, v in sorted(parsed.items())
        ]
        audit.record(
            actor,
            "partner.shares_set",
            "partner_share",
            "",
            after={
                "from": effective_from.isoformat(),
                **{str(k): str(v) for k, v in parsed.items()},
            },
        )
    return rows


def shares_on(day: datetime.date) -> dict[int, Decimal]:
    """The share of each partner on a date: the latest schedule starting on or before it."""
    latest = (
        PartnerShare.objects.filter(effective_from__lte=day)
        .order_by("-effective_from")
        .values_list("effective_from", flat=True)
        .first()
    )
    if latest is None:
        return {}
    return {s.partner_id: s.percent for s in PartnerShare.objects.filter(effective_from=latest)}


def settle_custody(
    *, actor: Any, partner: Partner, from_account_id: Any, doc_date: datetime.date, memo: str = ""
) -> Any:
    """FR-PT4: pay a negative custody with a transfer from Farm Cash or a bank. One action; the
    transfer is an ordinary pending document for the Owner to approve."""
    from apps.cash import services as cash

    require_member(actor)
    custody = FinancialAccount.objects.get(partner=partner)
    owed = -balances(partner.pk)["custody"]
    if owed <= 0:
        raise PartnerError("This partner's custody is not negative; there is nothing to settle")
    source = FinancialAccount.objects.filter(pk=from_account_id).first()
    if source is None or not source.holds_cash:
        raise PartnerError("Pay from Farm Cash or a bank account")
    return cash.create_transfer(
        actor=actor,
        from_account_id=source.pk,
        to_account_id=custody.pk,
        amount=owed,
        doc_date=doc_date,
        memo=memo or f"Settle custody of {partner.name}",
    )


# --- profit allocation (FR-PT5) and withdrawals (FR-PT6) ----------------------------------------


def _money(value: Any, what: str = "Amount") -> Decimal:
    try:
        amount = to_money(value, what)
    except MasterError as exc:
        raise PartnerError(str(exc)) from exc
    if amount <= 0:
        raise PartnerError(f"{what} must be more than zero")
    return amount


def _active_partner(value: Any) -> Partner:
    partner = Partner.objects.filter(pk=getattr(value, "pk", value)).first()
    if partner is None:
        raise PartnerError("Unknown partner")
    if not partner.is_active:
        raise PartnerError(f"{partner.name} is inactive")
    return partner


def _parse_allocation(lines: Any) -> list[tuple[Partner, Decimal]]:
    if not isinstance(lines, list) or not lines:
        raise PartnerError("Add at least one partner line")
    seen: set[int] = set()
    out: list[tuple[Partner, Decimal]] = []
    for row in lines:
        if not isinstance(row, dict):
            raise PartnerError("Each line needs a partner and an amount")
        partner = _active_partner(row.get("partner_id"))
        if partner.pk in seen:
            raise PartnerError(f"{partner.name} appears twice")
        seen.add(partner.pk)
        out.append((partner, _money(row.get("amount"), f"{partner.name}'s amount")))
    return out


def _write_allocation_lines(doc: ProfitAllocation, parsed: list[tuple[Partner, Decimal]]) -> None:
    for partner, amount in parsed:
        ProfitAllocationLine.objects.create(allocation=doc, partner=partner, amount=amount)


def create_allocation(
    *, actor: Any, doc_date: datetime.date, lines: Any, memo: str = ""
) -> ProfitAllocation:
    """Owner only (checked here, whatever the screen allowed). The lines are the total."""
    approvals.require_owner(actor)
    parsed = _parse_allocation(lines)
    with transaction.atomic():
        doc = approvals.create_document(ProfitAllocation, actor=actor, doc_date=doc_date, memo=memo)
        _write_allocation_lines(doc, parsed)
    return doc


def apply_allocation_edit(doc: ProfitAllocation, changes: dict[str, Any]) -> None:
    for key in ("memo", "doc_date"):
        if key in changes:
            setattr(doc, key, changes[key])
    if "lines" in changes:
        parsed = _parse_allocation(changes["lines"])
        doc.lines.all().delete()
        _write_allocation_lines(doc, parsed)


def split_cents(cents: int, shares: dict[int, Decimal]) -> dict[int, int]:
    """Largest-remainder split of whole cents by percent. The parts always add up to ``cents``
    exactly (when the shares total 100); ties go to the lower id so the answer is repeatable."""
    raw = {pid: Decimal(cents) * pct / HUNDRED for pid, pct in shares.items()}
    parts = {pid: int(v) for pid, v in raw.items()}
    left = cents - sum(parts.values())
    for pid in sorted(raw, key=lambda i: (-(raw[i] - parts[i]), i))[:left]:
        parts[pid] += 1
    return parts


def suggest_split(total: Any, day: datetime.date) -> list[dict[str, Any]]:
    """A starting point for the Owner (FR-PT3): the amount split by the shares in force on that
    date. Largest-remainder rounding, so the pieces always add up to exactly the amount; every
    line stays editable. Only active partners with a share take part."""
    amount = _money(total, "Amount")
    shares = {pid: pct for pid, pct in shares_on(day).items() if pct > 0}
    partners = {p.pk: p for p in Partner.objects.filter(pk__in=shares, is_active=True)}
    if not partners:
        raise PartnerError("No shares are set for that date")
    floors = split_cents(int(amount * 100), {pid: shares[pid] for pid in partners})
    return [
        {
            "partner_id": pid,
            "partner": partners[pid].name,
            "percent": f"{shares[pid]:.2f}",
            "amount": f"{Decimal(floors[pid]) / 100:.2f}",
        }
        for pid in sorted(partners, key=lambda i: partners[i].name.lower())
    ]


def _withdrawal_source(partner: Partner, account_id: Any) -> FinancialAccount:
    account = FinancialAccount.objects.filter(pk=getattr(account_id, "pk", account_id)).first()
    if account is None:
        raise PartnerError("Unknown account")
    if not account.is_active:
        raise PartnerError(f"{account.name} is inactive")
    if account.kind == FinancialAccount.Kind.CUSTODY and account.partner_id != partner.pk:
        raise PartnerError("A partner can only withdraw from their own custody")
    return account


def create_withdrawal(
    *,
    actor: Any,
    partner_id: Any,
    financial_account_id: Any,
    amount: Any,
    doc_date: datetime.date,
    memo: str = "",
) -> Withdrawal:
    partner = _active_partner(partner_id)
    with transaction.atomic():
        return approvals.create_document(
            Withdrawal,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            partner=partner,
            financial_account=_withdrawal_source(partner, financial_account_id),
            amount=_money(amount),
        )


def apply_withdrawal_edit(doc: Withdrawal, changes: dict[str, Any]) -> None:
    for key in ("memo", "doc_date"):
        if key in changes:
            setattr(doc, key, changes[key])
    if "partner" in changes:
        doc.partner = _active_partner(changes["partner"])
    if "financial_account" in changes or "partner" in changes:
        # re-check the pairing: a custody account must belong to the (new) partner
        doc.financial_account = _withdrawal_source(
            doc.partner, changes.get("financial_account", doc.financial_account_id)
        )
    if "amount" in changes:
        doc.amount = _money(changes["amount"])


def flags(partner_id: int) -> dict[str, bool]:
    """Red flags of FR-PT7: negative custody, negative payable, negative (over-drawn) profit."""
    b = balances(partner_id)
    return {
        "custody_negative": b["custody"] < 0,
        "payable_negative": b["payable"] < 0,
        "profit_negative": b["profit"] < 0,
    }
