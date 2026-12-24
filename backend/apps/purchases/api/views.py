"""Vendors, purchase items, bills, vendor payments and opening balances over HTTP (FR-V1..V6)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import HasPermission
from apps.approvals import services as approvals
from apps.approvals.models import Status
from apps.core.api import approve_if_owner, body, handled, idempotent, parse_date
from apps.purchases import selectors, services
from apps.purchases.models import (
    PurchaseBill,
    PurchaseItem,
    Vendor,
    VendorCreditNote,
    VendorOpeningBalance,
    VendorPayment,
)
from apps.purchases.services import PurchaseError

ERRORS = (PurchaseError, approvals.ApprovalError)
STATE = (approvals.InvalidState, approvals.Overdraft)
ZERO = Decimal("0.00")


def _m(value: Decimal) -> str:
    return f"{value:.2f}"


def _need_enabled(request: Request) -> None:
    """New and changed purchasing needs the plan; old records stay readable (FR-B3)."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and not services.purchases_enabled():
        raise PurchaseError("Purchases are not part of this farm's plan")


# --- vendors ------------------------------------------------------------------------------------


def ser_vendor(v: Vendor, balance: Decimal | None = None) -> dict[str, Any]:
    bal = selectors.vendor_balance(v.pk) if balance is None else balance
    return {
        "id": v.pk,
        "name": v.name,
        "phone": v.phone,
        "address": v.address,
        "notes": v.notes,
        "is_active": v.is_active,
        "balance": _m(bal),  # owed to the vendor; negative is an advance
        "advance": bal < 0,
    }


@api_view(["GET", "POST"])
@permission_classes([HasPermission("masters.view", write="masters.change")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def vendors(request: Request) -> Response:
    _need_enabled(request)
    if request.method == "GET":
        rows = list(Vendor.objects.order_by("name"))
        if request.query_params.get("active") == "1":
            rows = [r for r in rows if r.is_active]
        return Response([ser_vendor(v) for v in rows])
    d = body(request)
    vendor = services.create_vendor(
        actor=request.user,
        name=d.get("name"),
        phone=d.get("phone", ""),
        address=d.get("address", ""),
        notes=d.get("notes", ""),
        opening_balance=d.get("opening_balance"),
        opening_date=parse_date(d["opening_date"], PurchaseError)
        if d.get("opening_date")
        else None,
    )
    if d.get("approve_now"):
        for ob in VendorOpeningBalance.objects.filter(vendor=vendor, status=Status.PENDING):
            approve_if_owner(request, ob)
    return Response(ser_vendor(vendor), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("masters.view", write="masters.change")])
@handled(*ERRORS, conflict=STATE)
def vendor_detail(request: Request, pk: int) -> Response:
    _need_enabled(request)
    vendor = get_object_or_404(Vendor.objects, pk=pk)
    if request.method == "PATCH":
        d = body(request)
        vendor = services.update_vendor(
            vendor, actor=request.user, **{k: d[k] for k in services.VENDOR_FIELDS if k in d}
        )
    return Response(ser_vendor(vendor))


@api_view(["POST"])
@permission_classes([HasPermission("masters.change")])
@handled(*ERRORS)
def vendor_active(request: Request, pk: int, action: str) -> Response:
    if action not in ("activate", "deactivate"):
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    vendor = get_object_or_404(Vendor.objects, pk=pk)
    vendor = services.set_vendor_active(vendor, actor=request.user, active=action == "activate")
    return Response(ser_vendor(vendor))


# --- purchase items -----------------------------------------------------------------------------


def ser_item(i: PurchaseItem) -> dict[str, Any]:
    return {
        "id": i.pk,
        "name": i.name,
        "unit_label": i.unit_label,
        "default_rate": None if i.default_rate is None else _m(i.default_rate),
        "head_id": i.head_id,
        "head": i.head.name,
        "is_active": i.is_active,
    }


@api_view(["GET", "POST"])
@permission_classes([HasPermission("masters.view", write="masters.change")])
@idempotent
@handled(*ERRORS)
def items(request: Request) -> Response:
    _need_enabled(request)
    if request.method == "GET":
        return Response(
            [ser_item(i) for i in PurchaseItem.objects.select_related("head").order_by("name")]
        )
    d = body(request)
    item = services.create_item(
        actor=request.user,
        name=d.get("name"),
        unit_label=d.get("unit_label"),
        head_id=d.get("head_id"),
        default_rate=d.get("default_rate"),
    )
    return Response(
        ser_item(PurchaseItem.objects.select_related("head").get(pk=item.pk)),
        status=status.HTTP_201_CREATED,
    )


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("masters.view", write="masters.change")])
@handled(*ERRORS)
def item_detail(request: Request, pk: int) -> Response:
    _need_enabled(request)
    item = get_object_or_404(PurchaseItem.objects.select_related("head"), pk=pk)
    if request.method == "PATCH":
        d = body(request)
        keys = ("name", "unit_label", "head_id", "default_rate")
        services.update_item(item, actor=request.user, **{k: d[k] for k in keys if k in d})
        item = get_object_or_404(PurchaseItem.objects.select_related("head"), pk=pk)
    return Response(ser_item(item))


@api_view(["POST"])
@permission_classes([HasPermission("masters.change")])
@handled(*ERRORS)
def item_active(request: Request, pk: int, action: str) -> Response:
    if action not in ("activate", "deactivate"):
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    item = get_object_or_404(PurchaseItem.objects.select_related("head"), pk=pk)
    services.set_item_active(item, actor=request.user, active=action == "activate")
    return Response(ser_item(get_object_or_404(PurchaseItem.objects.select_related("head"), pk=pk)))


# --- shared document helpers --------------------------------------------------------------------


def _base(doc: Any) -> dict[str, Any]:
    return {
        "id": doc.pk,
        "doc_type": doc.doc_type,
        "number": doc.number,
        "doc_date": doc.doc_date.isoformat(),
        "status": doc.status,
        "memo": doc.memo,
        "summary": doc.describe(),
        "vendor_id": doc.vendor_id,
        "vendor": doc.vendor.name,
    }


def _window(request: Request, qs: Any) -> Any:
    p = request.query_params
    if p.get("from"):
        qs = qs.filter(doc_date__gte=parse_date(p["from"], PurchaseError, "From"))
    if p.get("to"):
        qs = qs.filter(doc_date__lte=parse_date(p["to"], PurchaseError, "To"))
    if p.get("vendor"):
        qs = qs.filter(vendor_id=p["vendor"])
    return qs


def _edit(request: Request, doc: Any, mapping: dict[str, str]) -> None:
    d = body(request)
    changes: dict[str, Any] = {}
    for key, name in mapping.items():
        if key in d:
            changes[name] = d[key]
    if "doc_date" in d:
        changes["doc_date"] = parse_date(d["doc_date"], PurchaseError)
    approvals.edit_pending(doc, actor=request.user, **changes)


# --- opening balances ---------------------------------------------------------------------------


def ser_vob(d: VendorOpeningBalance) -> dict[str, Any]:
    return {**_base(d), "amount": _m(d.amount)}


@api_view(["GET", "POST"])
@permission_classes([HasPermission("purchases.view", write="purchases.create")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def opening_balances(request: Request) -> Response:
    _need_enabled(request)
    if request.method == "GET":
        qs = _window(request, VendorOpeningBalance.objects.select_related("vendor"))
        return Response([ser_vob(r) for r in qs.order_by("-doc_date", "-id")])
    d = body(request)
    doc = services.create_opening_balance(
        actor=request.user,
        vendor_id=d.get("vendor_id"),
        amount=d.get("amount"),
        doc_date=parse_date(d.get("doc_date"), PurchaseError),
        memo=str(d.get("memo", "")),
    )
    return Response(ser_vob(approve_if_owner(request, doc)), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("purchases.view", write="purchases.create")])
@handled(*ERRORS, conflict=STATE)
def opening_balance_detail(request: Request, pk: int) -> Response:
    _need_enabled(request)
    qs = VendorOpeningBalance.objects.select_related("vendor")
    doc = get_object_or_404(qs, pk=pk)
    if request.method == "PATCH":
        _edit(request, doc, {"memo": "memo", "amount": "amount"})
        doc = get_object_or_404(qs, pk=pk)
    return Response(ser_vob(doc))


# --- bills --------------------------------------------------------------------------------------


def ser_bill(
    b: PurchaseBill, *, detail: bool = False, settlement: dict[str, Any] | None = None
) -> dict[str, Any]:
    data: dict[str, Any] = {
        **_base(b),
        "vendor_bill_no": b.vendor_bill_no,
        "lines_total": _m(b.lines_total),
        "discount": _m(b.discount),
        "net_total": _m(b.net_total),
        "paid": None,
        "due": None,
        "paid_status": None,  # known once approved: FIFO is computed from approved documents
        "duplicate_of": services.duplicate_bill_numbers(b.vendor_id, b.vendor_bill_no, b.pk),
    }
    if settlement is not None:
        data["paid"], data["due"] = _m(settlement["paid"]), _m(settlement["due"])
        data["paid_status"] = settlement["paid_status"]
    if detail:
        data["payments"] = [
            {
                "id": p.pk,
                "number": p.number,
                "status": p.status,
                "amount": _m(p.amount),
                "financial_account_id": p.financial_account_id,
                "financial_account": p.financial_account.name,
            }
            for p in VendorPayment.objects.filter(bill=b)
            .select_related("financial_account")
            .order_by("id")
        ]
        data["lines"] = [
            {
                "position": ln.position,
                "item_id": ln.item_id,
                "item": ln.item.name,
                "unit_label": ln.item.unit_label,
                "quantity": str(ln.quantity),
                "rate": _m(ln.rate),
                "amount": _m(ln.amount),
            }
            for ln in b.lines.select_related("item").order_by("position")
        ]
    return data


def _bill_detail(pk: int) -> dict[str, Any]:
    bill = get_object_or_404(PurchaseBill.objects.select_related("vendor"), pk=pk)
    settled = selectors.bill_settlement([bill.vendor_id]).get(bill.pk)
    return ser_bill(bill, detail=True, settlement=settled)


@api_view(["GET", "POST"])
@permission_classes([HasPermission("purchases.view", write="purchases.create")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def bills(request: Request) -> Response:
    _need_enabled(request)
    if request.method == "GET":
        qs = _window(request, PurchaseBill.objects.select_related("vendor"))
        rows = list(qs.order_by("-doc_date", "-id"))
        settled = selectors.bill_settlement({r.vendor_id for r in rows})
        wanted = request.query_params.get("paid_status")
        if wanted:
            rows = [r for r in rows if (settled.get(r.pk) or {}).get("paid_status") == wanted]
        counted = [r for r in rows if r.status in (Status.PENDING, Status.APPROVED)]
        return Response(
            {
                "rows": [ser_bill(r, settlement=settled.get(r.pk)) for r in rows],
                "count": len(counted),
                "total": _m(sum((r.net_total for r in counted), ZERO)),
                "still_owed": _m(
                    sum((Decimal(str(settled[r.pk]["due"])) for r in rows if r.pk in settled), ZERO)
                ),
            }
        )
    d = body(request)
    bill = services.create_bill_with_payments(
        payments=d.get("payments"),
        actor=request.user,
        vendor_id=d.get("vendor_id"),
        doc_date=parse_date(d.get("doc_date"), PurchaseError),
        lines=d.get("lines"),
        discount=d.get("discount"),
        vendor_bill_no=d.get("vendor_bill_no", ""),
        memo=str(d.get("memo", "")),
    )
    approved = approve_if_owner(request, bill)
    if approved.status == Status.APPROVED:
        for payment in VendorPayment.objects.filter(bill=bill, status=Status.PENDING):
            approvals.approve(payment, actor=request.user)
    return Response(_bill_detail(bill.pk), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("purchases.view", write="purchases.create")])
@handled(*ERRORS, conflict=STATE)
def bill_detail(request: Request, pk: int) -> Response:
    _need_enabled(request)
    bill = get_object_or_404(PurchaseBill.objects.select_related("vendor"), pk=pk)
    if request.method == "PATCH":
        d = body(request)
        changes: dict[str, Any] = {}
        for key in ("memo", "discount", "lines", "vendor_bill_no"):
            if key in d:
                changes[key] = d[key]
        if "doc_date" in d:
            changes["doc_date"] = parse_date(d["doc_date"], PurchaseError)
        if "vendor_id" in d:
            changes["vendor"] = d["vendor_id"]
        services.edit_bill_with_payments(
            bill, actor=request.user, payments=d.get("payments"), changes=changes
        )
    return Response(_bill_detail(pk))


# --- vendor payments ----------------------------------------------------------------------------


def ser_vpay(p: VendorPayment) -> dict[str, Any]:
    return {
        **_base(p),
        "amount": _m(p.amount),
        "financial_account_id": p.financial_account_id,
        "financial_account": p.financial_account.name,
        "bill_id": p.bill_id,
    }


@api_view(["GET", "POST"])
@permission_classes([HasPermission("purchases.view", write="purchases.create")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def payments(request: Request) -> Response:
    _need_enabled(request)
    qs0 = VendorPayment.objects.select_related("vendor", "financial_account")
    if request.method == "GET":
        qs = _window(request, qs0)
        if request.query_params.get("account"):
            qs = qs.filter(financial_account_id=request.query_params["account"])
        rows = list(qs.order_by("-doc_date", "-id"))
        counted = [r for r in rows if r.status in (Status.PENDING, Status.APPROVED)]
        return Response(
            {
                "rows": [ser_vpay(r) for r in rows],
                "count": len(counted),
                "total": _m(sum((r.amount for r in counted), ZERO)),
            }
        )
    d = body(request)
    doc = services.create_vendor_payment(
        actor=request.user,
        vendor_id=d.get("vendor_id"),
        financial_account_id=d.get("financial_account_id"),
        amount=d.get("amount"),
        doc_date=parse_date(d.get("doc_date"), PurchaseError),
        memo=str(d.get("memo", "")),
    )
    doc = approve_if_owner(request, doc)
    return Response(ser_vpay(get_object_or_404(qs0, pk=doc.pk)), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("purchases.view", write="purchases.create")])
@handled(*ERRORS, conflict=STATE)
def payment_detail(request: Request, pk: int) -> Response:
    _need_enabled(request)
    qs = VendorPayment.objects.select_related("vendor", "financial_account")
    doc = get_object_or_404(qs, pk=pk)
    if request.method == "PATCH":
        _edit(
            request,
            doc,
            {
                "memo": "memo",
                "amount": "amount",
                "vendor_id": "vendor",
                "financial_account_id": "financial_account",
            },
        )
        doc = get_object_or_404(qs, pk=pk)
    return Response(ser_vpay(doc))


# --- credit notes -------------------------------------------------------------------------------


def ser_vcn(n: VendorCreditNote, *, detail: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {**_base(n), "kind": n.kind, "amount": _m(n.amount)}
    if detail or n.kind == VendorCreditNote.Kind.GOODS:
        data["lines"] = [
            {
                "position": ln.position,
                "item_id": ln.item_id,
                "item": ln.item.name,
                "quantity": str(ln.quantity),
                "rate": _m(ln.rate),
                "amount": _m(ln.amount),
            }
            for ln in n.lines.select_related("item").order_by("position")
        ]
    return data


@api_view(["GET", "POST"])
@permission_classes([HasPermission("purchases.view", write="purchases.create")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def credit_notes(request: Request) -> Response:
    _need_enabled(request)
    if request.method == "GET":
        qs = _window(request, VendorCreditNote.objects.select_related("vendor"))
        rows = list(qs.order_by("-doc_date", "-id"))
        counted = [r for r in rows if r.status in (Status.PENDING, Status.APPROVED)]
        return Response(
            {
                "rows": [ser_vcn(r) for r in rows],
                "count": len(counted),
                "total": _m(sum((r.amount for r in counted), ZERO)),
            }
        )
    d = body(request)
    note = services.create_credit_note(
        actor=request.user,
        vendor_id=d.get("vendor_id"),
        doc_date=parse_date(d.get("doc_date"), PurchaseError),
        kind=d.get("kind"),
        lines=d.get("lines"),
        amount=d.get("amount"),
        memo=str(d.get("memo", "")),
    )
    note = approve_if_owner(request, note)
    return Response(
        ser_vcn(
            get_object_or_404(VendorCreditNote.objects.select_related("vendor"), pk=note.pk),
            detail=True,
        ),
        status=status.HTTP_201_CREATED,
    )


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("purchases.view", write="purchases.create")])
@handled(*ERRORS, conflict=STATE)
def credit_note_detail(request: Request, pk: int) -> Response:
    _need_enabled(request)
    qs = VendorCreditNote.objects.select_related("vendor")
    note = get_object_or_404(qs, pk=pk)
    if request.method == "PATCH":
        _edit(
            request,
            note,
            {"memo": "memo", "amount": "amount", "lines": "lines", "vendor_id": "vendor"},
        )
        note = get_object_or_404(qs, pk=pk)
    return Response(ser_vcn(note, detail=True))


# --- statement ----------------------------------------------------------------------------------


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
@handled(*ERRORS)
def statement(request: Request, pk: int) -> Response:
    """Vendor statement for a period (FR-V9), credit positive: what the farm owes."""
    _need_enabled(request)
    vendor = get_object_or_404(Vendor.objects, pk=pk)
    q = request.query_params
    start = parse_date(q["from"], PurchaseError, "From") if q.get("from") else None
    end = parse_date(q["to"], PurchaseError, "To") if q.get("to") else None
    return Response(
        {
            "vendor": ser_vendor(vendor),
            "from": start,
            "to": end,
            **selectors.vendor_statement(vendor.pk, start, end),
        }
    )
