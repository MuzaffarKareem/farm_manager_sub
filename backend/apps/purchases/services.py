"""Vendors, purchase items, bills, vendor payments and opening balances (FR-V1..V6).
Approval is done by apps/approvals; the overdraft guard comes with every document."""

from __future__ import annotations

import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from django.db import transaction

from apps.accounts.services import require_member
from apps.approvals import services as approvals
from apps.approvals.models import Status
from apps.audit import services as audit
from apps.cash.models import FinancialAccount
from apps.expenses.models import ExpenseHead
from apps.masters.services import MasterError, to_money

from .models import (
    PurchaseBill,
    PurchaseBillLine,
    PurchaseItem,
    Vendor,
    VendorCreditNote,
    VendorCreditNoteLine,
    VendorOpeningBalance,
    VendorPayment,
)

ZERO = Decimal("0.00")


class PurchaseError(ValueError):
    """A purchasing rule was broken (bad input). Mapped to a 400 answer."""


def purchases_enabled(farm_id: int | None = None) -> bool:
    """The one place the purchases module can be switched off by plan (FR-V10, M8)."""
    from apps.accounts.features import has_feature
    from apps.farms.context import require_farm_id

    return has_feature(farm_id if farm_id is not None else require_farm_id(), "purchases")


def _name(value: Any, what: str = "Name") -> str:
    text = str(value or "").strip()
    if not text:
        raise PurchaseError(f"{what} is required")
    return text


def _money(value: Any, what: str = "Amount", *, positive: bool = True) -> Decimal:
    try:
        amount = to_money(value, what)
    except MasterError as exc:
        raise PurchaseError(str(exc)) from exc
    if positive and amount <= 0:
        raise PurchaseError(f"{what} must be more than zero")
    return amount


# --- vendors ------------------------------------------------------------------------------------

VENDOR_FIELDS = ("name", "phone", "address", "notes")


def _vendor(value: Any, *, active: bool = True) -> Vendor:
    vendor = Vendor.objects.filter(pk=getattr(value, "pk", value)).first()
    if vendor is None:
        raise PurchaseError("Unknown vendor")
    if active and not vendor.is_active:
        raise PurchaseError(f"{vendor.name} is inactive")
    return vendor


def create_vendor(
    *,
    actor: Any,
    name: Any,
    phone: Any = "",
    address: Any = "",
    notes: Any = "",
    opening_balance: Any = None,
    opening_date: datetime.date | None = None,
) -> Vendor:
    """FR-V1; with an opening balance typed in (FR-V6) a pending VOB is made in the same step."""
    require_member(actor)
    text = _name(name)
    if Vendor.objects.filter(name__iexact=text).exists():
        raise PurchaseError(f"There is already a vendor called {text}")
    with transaction.atomic():
        vendor = Vendor.objects.create(
            name=text,
            phone=str(phone or "").strip(),
            address=str(address or "").strip(),
            notes=str(notes or ""),
        )
        audit.record(actor, "vendor.created", "vendor", vendor.pk, after={"name": text})
        if opening_balance not in (None, "", "0", "0.00"):
            create_opening_balance(
                actor=actor,
                vendor_id=vendor.pk,
                amount=opening_balance,
                doc_date=opening_date or datetime.date.today(),
            )
    return vendor


def update_vendor(vendor: Vendor, *, actor: Any, **changes: Any) -> Vendor:
    require_member(actor)
    unknown = set(changes) - set(VENDOR_FIELDS)
    if unknown:
        raise PurchaseError(f"Cannot change: {', '.join(sorted(unknown))}")
    with transaction.atomic():
        locked = Vendor.objects.select_for_update().get(pk=vendor.pk)
        before = {k: str(getattr(locked, k)) for k in changes}
        for key, value in changes.items():
            if key == "name":
                text = _name(value)
                if Vendor.objects.filter(name__iexact=text).exclude(pk=locked.pk).exists():
                    raise PurchaseError(f"There is already a vendor called {text}")
                locked.name = text
            else:
                setattr(
                    locked, key, str(value or "").strip() if key != "notes" else str(value or "")
                )
        locked.save()
        audit.record(
            actor,
            "vendor.updated",
            "vendor",
            locked.pk,
            before,
            {k: str(getattr(locked, k)) for k in changes},
        )
    return locked


def set_vendor_active(vendor: Vendor, *, actor: Any, active: bool) -> Vendor:
    require_member(actor)
    with transaction.atomic():
        locked = Vendor.objects.select_for_update().get(pk=vendor.pk)
        before = {"is_active": str(locked.is_active)}
        locked.is_active = active
        locked.save()
        audit.record(
            actor,
            "vendor.activated" if active else "vendor.deactivated",
            "vendor",
            locked.pk,
            before,
            {"is_active": str(active)},
        )
    return locked


# --- purchase items -----------------------------------------------------------------------------


def _head(value: Any) -> ExpenseHead:
    head = ExpenseHead.objects.filter(pk=getattr(value, "pk", value)).first()
    if head is None:
        raise PurchaseError("Unknown expense head")
    if not head.is_active:
        raise PurchaseError(f"{head.name} is inactive")
    return head


def _default_rate(value: Any) -> Decimal | None:
    return None if value in (None, "") else _money(value, "Default rate")


def create_item(
    *, actor: Any, name: Any, unit_label: Any, head_id: Any, default_rate: Any = None
) -> PurchaseItem:
    require_member(actor)
    text = _name(name)
    if PurchaseItem.objects.filter(name__iexact=text).exists():
        raise PurchaseError(f"There is already an item called {text}")
    with transaction.atomic():
        item = PurchaseItem.objects.create(
            name=text,
            unit_label=_name(unit_label, "Unit"),
            head=_head(head_id),
            default_rate=_default_rate(default_rate),
        )
        audit.record(actor, "purchase_item.created", "purchase_item", item.pk, after={"name": text})
    return item


def update_item(item: PurchaseItem, *, actor: Any, **changes: Any) -> PurchaseItem:
    require_member(actor)
    unknown = set(changes) - {"name", "unit_label", "head_id", "default_rate"}
    if unknown:
        raise PurchaseError(f"Cannot change: {', '.join(sorted(unknown))}")
    with transaction.atomic():
        locked = PurchaseItem.objects.select_for_update().get(pk=item.pk)
        before = {k: str(getattr(locked, k)) for k in changes}
        if "name" in changes:
            text = _name(changes["name"])
            if PurchaseItem.objects.filter(name__iexact=text).exclude(pk=locked.pk).exists():
                raise PurchaseError(f"There is already an item called {text}")
            locked.name = text
        if "unit_label" in changes:
            locked.unit_label = _name(changes["unit_label"], "Unit")
        if "head_id" in changes:
            locked.head = _head(changes["head_id"])
        if "default_rate" in changes:
            locked.default_rate = _default_rate(changes["default_rate"])
        locked.save()
        audit.record(
            actor,
            "purchase_item.updated",
            "purchase_item",
            locked.pk,
            before,
            {k: str(getattr(locked, k)) for k in changes},
        )
    return locked


def set_item_active(item: PurchaseItem, *, actor: Any, active: bool) -> PurchaseItem:
    require_member(actor)
    with transaction.atomic():
        locked = PurchaseItem.objects.select_for_update().get(pk=item.pk)
        before = {"is_active": str(locked.is_active)}
        locked.is_active = active
        locked.save()
        audit.record(
            actor,
            "purchase_item.activated" if active else "purchase_item.deactivated",
            "purchase_item",
            locked.pk,
            before,
            {"is_active": str(active)},
        )
    return locked


# --- opening balance ----------------------------------------------------------------------------


def create_opening_balance(
    *, actor: Any, vendor_id: Any, amount: Any, doc_date: datetime.date, memo: str = ""
) -> VendorOpeningBalance:
    with transaction.atomic():
        return approvals.create_document(
            VendorOpeningBalance,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            vendor=_vendor(vendor_id),
            amount=_money(amount),
        )


# --- bills --------------------------------------------------------------------------------------


def _quantity(value: Any, where: str) -> Decimal:
    try:
        qty = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise PurchaseError(f"{where}: quantity is not a number") from exc
    if qty != qty.quantize(Decimal("0.01")):
        raise PurchaseError(f"{where}: quantity has at most 2 decimal places")
    if qty <= 0:
        raise PurchaseError(f"{where}: quantity must be more than zero")
    return qty


def build_bill_lines(raw: Any) -> list[dict[str, Any]]:
    """Validate and price typed lines: amount = quantity x rate, rounded half-up once (FR-V3)."""
    if not isinstance(raw, list) or not raw:
        raise PurchaseError("A bill needs at least one line")
    built = []
    for position, row in enumerate(raw, start=1):
        where = f"Line {position}"
        if not isinstance(row, dict):
            raise PurchaseError(f"{where} is not valid")
        item = PurchaseItem.objects.filter(pk=row.get("item_id")).first()
        if item is None:
            raise PurchaseError(f"{where}: unknown item")
        if not item.is_active:
            raise PurchaseError(f"{where}: {item.name} is inactive")
        if not item.head.is_active:
            raise PurchaseError(f"{where}: {item.head.name} is inactive")
        quantity = _quantity(row.get("quantity"), where)
        try:
            rate = _money(row.get("rate"), f"{where}: rate")
        except PurchaseError as exc:
            raise PurchaseError(str(exc)) from exc
        amount = (quantity * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if amount <= 0:
            raise PurchaseError(f"{where}: amount rounds to zero")
        built.append(
            {
                "position": position,
                "item": item,
                "quantity": quantity,
                "rate": rate,
                "amount": amount,
            }
        )
    return built


def _bill_discount(value: Any, lines_total: Decimal) -> Decimal:
    if value in (None, "", 0, "0"):
        return ZERO
    discount = _money(value, "Discount", positive=False)
    if discount < 0:
        raise PurchaseError("Discount cannot be negative")
    if discount != 0 and discount >= lines_total:
        raise PurchaseError("Discount must be less than the bill lines")
    return discount


def _write_bill_lines(bill: PurchaseBill, built: list[dict[str, Any]]) -> Decimal:
    total = ZERO
    for b in built:
        PurchaseBillLine.objects.create(
            bill=bill,
            position=b["position"],
            item=b["item"],
            quantity=b["quantity"],
            rate=b["rate"],
            amount=b["amount"],
        )
        total += b["amount"]
    return total


def create_bill(
    *,
    actor: Any,
    vendor_id: Any,
    doc_date: datetime.date,
    lines: Any,
    discount: Any = None,
    vendor_bill_no: Any = "",
    memo: str = "",
) -> PurchaseBill:
    with transaction.atomic():
        vendor = _vendor(vendor_id)
        built = build_bill_lines(lines)
        lines_total = sum((b["amount"] for b in built), ZERO)
        disc = _bill_discount(discount, lines_total)
        bill = approvals.create_document(
            PurchaseBill,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            vendor=vendor,
            vendor_bill_no=str(vendor_bill_no or "").strip(),
            lines_total=lines_total,
            discount=disc,
            net_total=lines_total - disc,
        )
        _write_bill_lines(bill, built)
    return bill


def apply_bill_edit(bill: PurchaseBill, changes: dict[str, Any]) -> None:
    """Called by approvals.edit_pending on the locked, pending bill (FR-V3)."""
    if bill.payments.filter(status=Status.APPROVED).exists() and "vendor" in changes:
        raise PurchaseError("A payment was approved with this bill; keep its vendor")
    for plain in ("memo", "doc_date"):
        if plain in changes:
            setattr(bill, plain, changes[plain])
    if "vendor_bill_no" in changes:
        bill.vendor_bill_no = str(changes["vendor_bill_no"] or "").strip()
    if "vendor" in changes:
        bill.vendor = _vendor(changes["vendor"])
    if "lines" in changes:
        built = build_bill_lines(changes["lines"])
        bill.lines.all().delete()
        bill.lines_total = _write_bill_lines(bill, built)
    if "discount" in changes or "lines" in changes:
        bill.discount = _bill_discount(changes.get("discount", bill.discount), bill.lines_total)
    bill.net_total = bill.lines_total - bill.discount


def duplicate_bill_numbers(vendor_id: int, number: str, exclude_pk: int | None = None) -> list[str]:
    """Numbers of live bills from this vendor with the same vendor bill number: a warning only."""
    if not number.strip():
        return []
    qs = PurchaseBill.objects.filter(
        vendor_id=vendor_id,
        vendor_bill_no__iexact=number.strip(),
        status__in=[Status.PENDING, Status.APPROVED],
    )
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return list(qs.values_list("number", flat=True))


# --- vendor payments ----------------------------------------------------------------------------


def _paying_account(value: Any) -> FinancialAccount:
    account = FinancialAccount.objects.filter(pk=getattr(value, "pk", value)).first()
    if account is None:
        raise PurchaseError("Unknown cash or bank account")
    if not account.is_active:
        raise PurchaseError(f"{account.name} is inactive")
    return account


def create_vendor_payment(
    *,
    actor: Any,
    vendor_id: Any,
    financial_account_id: Any,
    amount: Any,
    doc_date: datetime.date,
    memo: str = "",
    bill: PurchaseBill | None = None,
) -> VendorPayment:
    with transaction.atomic():
        return approvals.create_document(
            VendorPayment,
            actor=actor,
            doc_date=doc_date,
            memo=memo,
            vendor=_vendor(vendor_id),
            financial_account=_paying_account(financial_account_id),
            amount=_money(amount),
            bill=bill,
        )


def apply_vendor_payment_edit(payment: VendorPayment, changes: dict[str, Any]) -> None:
    if payment.bill_id is not None and ("vendor" in changes or "doc_date" in changes):
        raise PurchaseError("A payment entered with a bill follows that bill's vendor and date")
    for plain in ("memo", "doc_date"):
        if plain in changes:
            setattr(payment, plain, changes[plain])
    if "vendor" in changes:
        payment.vendor = _vendor(changes["vendor"])
    if "financial_account" in changes:
        payment.financial_account = _paying_account(changes["financial_account"])
    if "amount" in changes:
        payment.amount = _money(changes["amount"])


# --- bill + paid-now lines, all or nothing (FR-V4) ------------------------------------------------


def _payment_lines(raw: Any) -> list[dict[str, Any]]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or not all(isinstance(x, dict) for x in raw):
        raise PurchaseError("Payment lines are not valid")
    return raw


def create_bill_with_payments(
    *, actor: Any, payments: Any = None, **bill_fields: Any
) -> PurchaseBill:
    lines = _payment_lines(payments)
    with transaction.atomic():
        bill = create_bill(actor=actor, **bill_fields)
        for line in lines:
            create_vendor_payment(
                actor=actor,
                vendor_id=bill.vendor_id,
                financial_account_id=line.get("financial_account_id"),
                amount=line.get("amount"),
                doc_date=bill.doc_date,
                memo=f"Paid with {bill.number}",
                bill=bill,
            )
    return bill


def edit_bill_with_payments(
    bill: PurchaseBill, *, actor: Any, payments: Any = None, changes: dict[str, Any] | None = None
) -> PurchaseBill:
    """Edit a pending bill and its payment lines together; removing a pending payment line
    cancels it with a reason (FR-A8 applied to bills); approved payments are only listed."""
    changes = dict(changes or {})
    wanted = None if payments is None else _payment_lines(payments)
    with transaction.atomic():
        if changes:
            bill = approvals.edit_pending(bill, actor=actor, **changes)
        elif bill.status != Status.PENDING:
            raise approvals.InvalidState("Only pending documents can be edited")
        if wanted is None:
            _follow_bill(bill)
            return bill
        mine = {p.pk: p for p in VendorPayment.objects.filter(bill=bill)}
        kept: set[int] = set()
        for line in wanted:
            pid = line.get("id")
            if pid is None:
                create_vendor_payment(
                    actor=actor,
                    vendor_id=bill.vendor_id,
                    financial_account_id=line.get("financial_account_id"),
                    amount=line.get("amount"),
                    doc_date=bill.doc_date,
                    memo=f"Paid with {bill.number}",
                    bill=bill,
                )
                continue
            payment = mine.get(pid)
            if payment is None:
                raise PurchaseError("That payment does not belong to this bill")
            if payment.status != Status.PENDING:
                raise PurchaseError(
                    f"{payment.number} is {payment.status}; it cannot be edited here"
                )
            kept.add(payment.pk)
            edits: dict[str, Any] = {}
            if "financial_account_id" in line:
                edits["financial_account"] = line["financial_account_id"]
            if "amount" in line:
                edits["amount"] = line["amount"]
            if edits:
                approvals.edit_pending(payment, actor=actor, **edits)
        for pid, payment in mine.items():
            if pid not in kept and payment.status == Status.PENDING:
                approvals.cancel_by_creator(
                    payment, actor=actor, reason=f"Removed from {bill.number} while editing"
                )
        _follow_bill(bill)
    return bill


def _follow_bill(bill: PurchaseBill) -> None:
    for payment in VendorPayment.objects.filter(bill=bill, status=Status.PENDING):
        if payment.doc_date != bill.doc_date or payment.vendor_id != bill.vendor_id:
            payment.doc_date = bill.doc_date
            payment.vendor_id = bill.vendor_id
            payment.save(update_fields=["doc_date", "vendor"])


# --- credit notes (FR-V7) -----------------------------------------------------------------------


def _write_note_lines(note: VendorCreditNote, built: list[dict[str, Any]]) -> Decimal:
    total = ZERO
    for b in built:
        VendorCreditNoteLine.objects.create(
            note=note,
            position=b["position"],
            item=b["item"],
            quantity=b["quantity"],
            rate=b["rate"],
            amount=b["amount"],
        )
        total += b["amount"]
    return total


def create_credit_note(
    *,
    actor: Any,
    vendor_id: Any,
    doc_date: datetime.date,
    kind: Any,
    lines: Any = None,
    amount: Any = None,
    memo: str = "",
) -> VendorCreditNote:
    """Goods returned: priced lines, credited to each item's expense account. Discount: one
    amount credited to Purchase Discounts."""
    with transaction.atomic():
        vendor = _vendor(vendor_id)
        if kind == VendorCreditNote.Kind.GOODS:
            built = build_bill_lines(lines)
            total = sum((b["amount"] for b in built), ZERO)
            note = approvals.create_document(
                VendorCreditNote,
                actor=actor,
                doc_date=doc_date,
                memo=memo,
                vendor=vendor,
                kind=kind,
                amount=total,
            )
            _write_note_lines(note, built)
            return note
        if kind == VendorCreditNote.Kind.DISCOUNT:
            if lines:
                raise PurchaseError("A discount credit note has no item lines")
            return approvals.create_document(
                VendorCreditNote,
                actor=actor,
                doc_date=doc_date,
                memo=memo,
                vendor=vendor,
                kind=kind,
                amount=_money(amount),
            )
        raise PurchaseError("A credit note is either goods returned or a discount")


def apply_credit_note_edit(note: VendorCreditNote, changes: dict[str, Any]) -> None:
    for plain in ("memo", "doc_date"):
        if plain in changes:
            setattr(note, plain, changes[plain])
    if "vendor" in changes:
        note.vendor = _vendor(changes["vendor"])
    if "lines" in changes:
        if note.kind != VendorCreditNote.Kind.GOODS:
            raise PurchaseError("A discount credit note has no item lines")
        built = build_bill_lines(changes["lines"])
        note.lines.all().delete()
        note.amount = _write_note_lines(note, built)
    if "amount" in changes:
        if note.kind != VendorCreditNote.Kind.DISCOUNT:
            raise PurchaseError("The amount of a goods credit note follows its lines")
        note.amount = _money(changes["amount"])
