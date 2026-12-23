"""Reports over HTTP: GET only. ``?as=csv`` downloads the same table (SRS 16)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.http import HttpResponse
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import IsFarmStaff
from apps.reports import sales
from apps.reports.csvout import to_csv
from apps.reports.periods import farm_today, read_period
from apps.reports.report import Report, ReportError, cell


def serialize(report: Report, farm_name: str, printed: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "key": report.key,
        "title": report.title,
        "basis": report.basis,
        "farm": farm_name,
        "printed": printed.isoformat(),
        "period": {"from": report.period[0].isoformat(), "to": report.period[1].isoformat()}
        if report.period
        else None,
        "as_of": report.as_of.isoformat() if report.as_of else None,
        "columns": [{"key": c.key, "label": c.label, "kind": c.kind} for c in report.columns],
        "rows": [{c.key: cell(r.get(c.key)) for c in report.columns} for r in report.rows],
        "totals": None
        if report.totals is None
        else {c.key: cell(report.totals.get(c.key)) for c in report.columns},
    }
    out.update(report.extra)
    return out


def respond(request: Request, build: Callable[[Any], Report]) -> Response | HttpResponse:
    """Build the report for the request's farm and answer as JSON or CSV."""
    farm = request._request.farm  # type: ignore[attr-defined]
    today = farm_today(farm)
    try:
        report = build(today)
    except ReportError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    fmt = request.query_params.get("as", "json")
    if fmt == "csv":
        return to_csv(report)
    if fmt != "json":
        return Response({"detail": "as must be json or csv"}, status=400)
    return Response(serialize(report, farm.name, today))


def _ranged(fn: Callable[[Any], Report]) -> Callable[[Request], Response | HttpResponse]:
    @api_view(["GET"])
    @permission_classes([IsFarmStaff])
    def view(request: Request) -> Response | HttpResponse:
        return respond(request, lambda today: fn(read_period(request.query_params, today)))

    return view


daily_sales = _ranged(sales.daily_sales)
eggs_by_category = _ranged(sales.eggs_by_category)
average_rate = _ranged(sales.average_rate)
sales_by_customer = _ranged(sales.sales_by_customer)


@api_view(["GET"])
@permission_classes([IsFarmStaff])
def payments_received(request: Request) -> Response | HttpResponse:
    group = request.query_params.get("group", "customer")

    def build(today: Any) -> Report:
        if group not in ("customer", "account"):
            raise ReportError("group must be customer or account")
        return sales.payments_received(read_period(request.query_params, today), group)

    return respond(request, build)
