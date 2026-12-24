from __future__ import annotations

import datetime
from decimal import Decimal

from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import HasPermission
from apps.ledger import selectors
from apps.ledger.models import Account


@api_view(["GET"])
@permission_classes([HasPermission("ledger.view")])
def accounts(request: Request) -> Response:
    return Response(list(Account.objects.values("id", "code", "name", "is_active")))


@api_view(["GET"])
@permission_classes([HasPermission("ledger.view")])
def trial_balance(request: Request) -> Response:
    """Read-only. The total is zero when the books balance (NF1)."""
    raw = request.query_params.get("as_of")
    try:
        as_of = datetime.date.fromisoformat(raw) if raw else timezone.localdate()
    except ValueError:
        return Response({"detail": "as_of must be YYYY-MM-DD"}, status=status.HTTP_400_BAD_REQUEST)
    rows = selectors.trial_balance(as_of)
    total = sum((b for _, b in rows), Decimal("0.00"))
    return Response(
        {
            "as_of": as_of.isoformat(),
            "rows": [{"code": c, "balance": f"{b:.2f}"} for c, b in rows],
            "total": f"{total:.2f}",
        }
    )
