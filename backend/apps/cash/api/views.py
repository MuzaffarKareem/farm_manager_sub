from __future__ import annotations

import datetime
from typing import Any

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import HasPermission
from apps.cash import services
from apps.cash.models import FinancialAccount
from apps.cash.services import CashError
from apps.core.api import body, handled
from apps.ledger.selectors import financial_account_balance, financial_account_statement


def _row(a: FinancialAccount) -> dict[str, Any]:
    return {
        "id": a.pk,
        "name": a.name,
        "kind": a.kind,
        "partner_id": a.partner_id,
        "holds_cash": a.holds_cash,  # false for custody, which may go negative (flagged)
        "is_active": a.is_active,
        "balance": f"{financial_account_balance(a.pk):.2f}",
        "negative": financial_account_balance(a.pk) < 0,
    }


@api_view(["GET", "POST"])
@permission_classes([HasPermission("masters.view", write="masters.change")])
@handled(CashError)
def accounts(request: Request) -> Response:
    if request.method == "GET":
        return Response([_row(a) for a in FinancialAccount.objects.order_by("kind", "name")])
    account = services.add_bank_account(actor=request.user, name=body(request).get("name"))
    return Response(_row(account), status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([HasPermission("masters.change")])
@handled(CashError)
def set_active(request: Request, pk: int, action: str) -> Response:
    if action not in ("activate", "deactivate"):
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    account = get_object_or_404(FinancialAccount.objects, pk=pk)
    account = services.set_active(account, actor=request.user, active=action == "activate")
    return Response(_row(account))


def _opt_date(value: Any, what: str) -> datetime.date | None:
    if not value:
        return None
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise CashError(f"{what} must be YYYY-MM-DD") from exc


@api_view(["GET"])
@permission_classes([HasPermission("cash.view")])
@handled(CashError)
def statement(request: Request, pk: int) -> Response:
    """Money in and out of one account with a running balance (FR-K1)."""
    account = get_object_or_404(FinancialAccount.objects, pk=pk)
    start = _opt_date(request.query_params.get("from"), "From")
    end = _opt_date(request.query_params.get("to"), "To")
    data = financial_account_statement(account.pk, start, end)
    return Response({"account": _row(account), "from": start, "to": end, **data})
