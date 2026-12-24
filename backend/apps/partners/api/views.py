"""Partners, shares, statements, profit allocation and withdrawals over HTTP (FR-PT1..PT7)."""

from __future__ import annotations

import datetime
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
from apps.cash.api.documents import ser_trf
from apps.cash.models import FinancialAccount
from apps.cash.services import CashError
from apps.core.api import approve_if_owner, body, handled, idempotent, parse_date
from apps.ledger.selectors import partner_statement
from apps.partners import services
from apps.partners.models import Partner, PartnerShare, ProfitAllocation, Withdrawal
from apps.partners.services import PartnerError

ERRORS = (PartnerError, approvals.ApprovalError)
STATE = (approvals.InvalidState, approvals.Overdraft)


def ser_partner(p: Partner) -> dict[str, Any]:
    b = services.balances(p.pk)
    custody = FinancialAccount.objects.filter(partner=p).values_list("pk", flat=True).first()
    return {
        "id": p.pk,
        "name": p.name,
        "phone": p.phone,
        "notes": p.notes,
        "is_active": p.is_active,
        "custody_account_id": custody,
        "balances": {k: f"{v:.2f}" for k, v in b.items()},
        "flags": services.flags(p.pk),
    }


# --- partners -----------------------------------------------------------------------------------


@api_view(["GET", "POST"])
@permission_classes([HasPermission("partners.view", write="partners.create")])
@idempotent
@handled(*ERRORS)
def partners(request: Request) -> Response:
    if request.method == "GET":
        rows = [ser_partner(p) for p in Partner.objects.order_by("name")]
        flagged = sum(1 for r in rows if any(r["flags"].values()))
        return Response({"rows": rows, "flagged": flagged})
    d = body(request)
    p = services.create_partner(
        actor=request.user,
        name=d.get("name"),
        phone=str(d.get("phone", "")),
        notes=str(d.get("notes", "")),
    )
    return Response(ser_partner(p), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("partners.view", write="partners.create")])
@handled(*ERRORS)
def partner_detail(request: Request, pk: int) -> Response:
    p = get_object_or_404(Partner.objects, pk=pk)
    if request.method == "PATCH":
        d = body(request)
        p = services.update_partner(
            p, actor=request.user, **{k: d[k] for k in ("name", "phone", "notes") if k in d}
        )
    return Response(ser_partner(p))


@api_view(["POST"])
@permission_classes([HasPermission("partners.create")])
@handled(*ERRORS)
def partner_active(request: Request, pk: int, action: str) -> Response:
    if action not in ("activate", "deactivate"):
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    p = get_object_or_404(Partner.objects, pk=pk)
    p = services.set_active(p, actor=request.user, active=action == "activate")
    return Response(ser_partner(p))


@api_view(["GET"])
@permission_classes([HasPermission("partners.view")])
@handled(PartnerError)
def statement(request: Request, pk: int) -> Response:
    """One balance at a time, each with a running balance (FR-PT7)."""
    p = get_object_or_404(Partner.objects, pk=pk)
    q = request.query_params
    which = q.get("balance", "custody")
    if which not in ("custody", "payable", "profit"):
        raise PartnerError("balance must be custody, payable or profit")
    start = parse_date(q["from"], PartnerError, "From") if q.get("from") else None
    end = parse_date(q["to"], PartnerError, "To") if q.get("to") else None
    data = partner_statement(p.pk, which, start, end)
    return Response({"partner": ser_partner(p), "balance": which, **data})


# --- shares -------------------------------------------------------------------------------------


def _schedule() -> list[dict[str, Any]]:
    rows = PartnerShare.objects.select_related("partner").order_by(
        "-effective_from", "partner__name"
    )
    out: dict[datetime.date, list[dict[str, Any]]] = {}
    for s in rows:
        out.setdefault(s.effective_from, []).append(
            {"partner_id": s.partner_id, "partner": s.partner.name, "percent": f"{s.percent:.2f}"}
        )
    return [{"effective_from": d.isoformat(), "shares": v} for d, v in out.items()]


@api_view(["GET", "PUT"])
@permission_classes([HasPermission("partners.view", write="partners.create")])
@handled(*ERRORS)
def shares(request: Request) -> Response:
    if request.method == "PUT":
        d = body(request)
        raw = d.get("shares")
        if not isinstance(raw, dict):
            raise PartnerError("Send shares as {partner id: percent}")
        try:
            percents = {int(k): v for k, v in raw.items()}
        except ValueError as exc:
            raise PartnerError("Partner ids are numbers") from exc
        services.set_shares(
            actor=request.user,
            effective_from=parse_date(d.get("effective_from"), PartnerError, "Effective from"),
            percents=percents,
        )
    return Response({"schedule": _schedule()})


@api_view(["GET"])
@permission_classes([HasPermission("partners.view")])
@handled(PartnerError)
def suggest_split(request: Request) -> Response:
    q = request.query_params
    day = parse_date(q.get("date") or datetime.date.today().isoformat(), PartnerError)
    rows = services.suggest_split(q.get("amount"), day)
    total = sum((Decimal(r["amount"]) for r in rows), Decimal("0.00"))
    return Response({"rows": rows, "total": f"{total:.2f}"})


# --- settle custody -----------------------------------------------------------------------------


@api_view(["POST"])
@permission_classes([HasPermission("partners.create")])
@idempotent
@handled(*ERRORS, CashError, conflict=(approvals.Overdraft,))
def settle_custody(request: Request, pk: int) -> Response:
    """One button pays a negative custody with a transfer from Farm Cash or a bank (FR-PT4)."""
    partner = get_object_or_404(Partner.objects, pk=pk)
    d: dict[str, Any] = body(request)
    transfer = services.settle_custody(
        actor=request.user,
        partner=partner,
        from_account_id=d.get("from_account_id"),
        doc_date=parse_date(d.get("doc_date"), PartnerError),
        memo=str(d.get("memo", "")),
    )
    transfer = approve_if_owner(request, transfer)
    return Response(ser_trf(transfer), status=status.HTTP_201_CREATED)


# --- profit allocation (Owner only to create and edit) ------------------------------------------


def ser_allocation(d: ProfitAllocation) -> dict[str, Any]:
    return {
        "id": d.pk,
        "doc_type": d.doc_type,
        "number": d.number,
        "doc_date": d.doc_date.isoformat(),
        "status": d.status,
        "memo": d.memo,
        "summary": d.describe(),
        "total": f"{d.total:.2f}",
        "lines": [
            {"partner_id": ln.partner_id, "partner": ln.partner.name, "amount": f"{ln.amount:.2f}"}
            for ln in d.lines.select_related("partner").order_by("partner__name")
        ],
    }


def ser_withdrawal(d: Withdrawal) -> dict[str, Any]:
    return {
        "id": d.pk,
        "doc_type": d.doc_type,
        "number": d.number,
        "doc_date": d.doc_date.isoformat(),
        "status": d.status,
        "memo": d.memo,
        "summary": d.describe(),
        "partner_id": d.partner_id,
        "partner": d.partner.name,
        "financial_account_id": d.financial_account_id,
        "financial_account": d.financial_account.name,
        "amount": f"{d.amount:.2f}",
    }


def _window(request: Request, qs: Any) -> Any:
    p = request.query_params
    if p.get("from"):
        qs = qs.filter(doc_date__gte=parse_date(p["from"], PartnerError, "From"))
    if p.get("to"):
        qs = qs.filter(doc_date__lte=parse_date(p["to"], PartnerError, "To"))
    if p.get("status"):
        qs = qs.filter(status=p["status"])
    return qs


@api_view(["GET", "POST"])
@permission_classes([HasPermission("partners.view", write="partners.allocate_profit")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def allocations(request: Request) -> Response:
    if request.method == "GET":
        rows = list(_window(request, ProfitAllocation.objects.all()).order_by("-doc_date", "-id"))
        counted = [r for r in rows if r.status in (Status.PENDING, Status.APPROVED)]
        return Response(
            {
                "rows": [ser_allocation(r) for r in rows],
                "count": len(counted),
                "total": f"{sum((r.total for r in counted), Decimal('0.00')):.2f}",
            }
        )
    d = body(request)
    doc = services.create_allocation(
        actor=request.user,
        doc_date=parse_date(d.get("doc_date"), PartnerError),
        lines=d.get("lines"),
        memo=str(d.get("memo", "")),
    )
    return Response(ser_allocation(approve_if_owner(request, doc)), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("partners.view", write="partners.allocate_profit")])
@handled(*ERRORS, conflict=STATE)
def allocation_detail(request: Request, pk: int) -> Response:
    doc = get_object_or_404(ProfitAllocation.objects, pk=pk)
    if request.method == "PATCH":
        d = body(request)
        changes: dict[str, Any] = {k: d[k] for k in ("memo", "lines") if k in d}
        if "doc_date" in d:
            changes["doc_date"] = parse_date(d["doc_date"], PartnerError)
        approvals.edit_pending(doc, actor=request.user, **changes)
        doc = get_object_or_404(ProfitAllocation.objects, pk=pk)
    return Response(ser_allocation(doc))


# --- withdrawals --------------------------------------------------------------------------------


@api_view(["GET", "POST"])
@permission_classes([HasPermission("partners.view", write="partners.create")])
@idempotent
@handled(*ERRORS, conflict=STATE)
def withdrawals(request: Request) -> Response:
    if request.method == "GET":
        qs = _window(request, Withdrawal.objects.select_related("partner", "financial_account"))
        if request.query_params.get("partner"):
            qs = qs.filter(partner_id=request.query_params["partner"])
        rows = list(qs.order_by("-doc_date", "-id"))
        counted = [r for r in rows if r.status in (Status.PENDING, Status.APPROVED)]
        return Response(
            {
                "rows": [ser_withdrawal(r) for r in rows],
                "count": len(counted),
                "total": f"{sum((r.amount for r in counted), Decimal('0.00')):.2f}",
            }
        )
    d = body(request)
    doc = services.create_withdrawal(
        actor=request.user,
        partner_id=d.get("partner_id"),
        financial_account_id=d.get("financial_account_id"),
        amount=d.get("amount"),
        doc_date=parse_date(d.get("doc_date"), PartnerError),
        memo=str(d.get("memo", "")),
    )
    return Response(ser_withdrawal(approve_if_owner(request, doc)), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
@permission_classes([HasPermission("partners.view", write="partners.create")])
@handled(*ERRORS, conflict=STATE)
def withdrawal_detail(request: Request, pk: int) -> Response:
    qs = Withdrawal.objects.select_related("partner", "financial_account")
    doc = get_object_or_404(qs, pk=pk)
    if request.method == "PATCH":
        d = body(request)
        keys = {
            "memo": "memo",
            "amount": "amount",
            "partner_id": "partner",
            "financial_account_id": "financial_account",
        }
        changes: dict[str, Any] = {f: d[k] for k, f in keys.items() if k in d}
        if "doc_date" in d:
            changes["doc_date"] = parse_date(d["doc_date"], PartnerError)
        approvals.edit_pending(doc, actor=request.user, **changes)
        doc = get_object_or_404(qs, pk=pk)
    return Response(ser_withdrawal(doc))
