"""Reports over HTTP: GET only. ``?as=csv`` downloads the same table (SRS 16)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any

from django.http import HttpResponse
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import HasPermission
from apps.farms.branding import brand_name
from apps.reports import accounts, aging, carryover, day, money, month, sales
from apps.reports import dashboard as dash
from apps.reports.csvout import to_csv
from apps.reports.periods import farm_today, read_as_of, read_period
from apps.reports.report import Column, Report, ReportError, cell


def _rows(columns: list[Column], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Only the declared columns, plus any ``_hint`` key a row carries for the screen."""
    return [
        {
            **{c.key: cell(r.get(c.key)) for c in columns},
            **{k: v for k, v in r.items() if k[0] == "_"},
        }
        for r in rows
    ]


def _totals(columns: list[Column], totals: dict[str, Any] | None) -> dict[str, Any] | None:
    return None if totals is None else {c.key: cell(totals.get(c.key)) for c in columns}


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
        "rows": _rows(report.columns, report.rows),
        "totals": _totals(report.columns, report.totals),
        "sections": [
            {
                "title": sec.title,
                "columns": [{"key": c.key, "label": c.label, "kind": c.kind} for c in sec.columns],
                "rows": _rows(sec.columns, sec.rows),
                "totals": _totals(sec.columns, sec.totals),
            }
            for sec in report.sections
        ],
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
    return Response(serialize(report, brand_name(farm), today))


def _ranged(fn: Callable[[Any], Report]) -> Callable[[Request], Response | HttpResponse]:
    @api_view(["GET"])
    @permission_classes([HasPermission("reports.view")])
    def view(request: Request) -> Response | HttpResponse:
        return respond(request, lambda today: fn(read_period(request.query_params, today)))

    return view


daily_sales = _ranged(sales.daily_sales)
eggs_by_category = _ranged(sales.eggs_by_category)
average_rate = _ranged(sales.average_rate)
sales_by_customer = _ranged(sales.sales_by_customer)


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
def payments_received(request: Request) -> Response | HttpResponse:
    group = request.query_params.get("group", "customer")

    def build(today: Any) -> Report:
        if group not in ("customer", "account"):
            raise ReportError("group must be customer or account")
        return sales.payments_received(read_period(request.query_params, today), group)

    return respond(request, build)


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
def cash_book(request: Request) -> Response | HttpResponse:
    return respond(
        request,
        lambda today: money.cash_book(
            request.query_params.get("account"), read_period(request.query_params, today)
        ),
    )


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
def trial_balance(request: Request) -> Response | HttpResponse:
    return respond(
        request, lambda today: money.trial_balance(read_as_of(request.query_params, today))
    )


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
def money_check(request: Request) -> Response | HttpResponse:
    return respond(
        request, lambda today: money.money_check(read_as_of(request.query_params, today))
    )


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
def day_summary(request: Request) -> Response | HttpResponse:
    return respond(
        request,
        lambda today: day.day_summary(
            read_as_of({"as_of": request.query_params.get("day")}, today)
        ),
    )


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
def receivables_aging(request: Request) -> Response | HttpResponse:
    return respond(
        request, lambda today: aging.receivables_aging(read_as_of(request.query_params, today))
    )


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
def payables_aging(request: Request) -> Response | HttpResponse:
    return respond(
        request, lambda today: aging.payables_aging(read_as_of(request.query_params, today))
    )


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
def partner_balances(request: Request) -> Response | HttpResponse:
    return respond(
        request, lambda today: accounts.partner_balances(read_as_of(request.query_params, today))
    )


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
def expense_detail(request: Request) -> Response | HttpResponse:
    return respond(
        request,
        lambda today: accounts.expense_detail(
            read_period(request.query_params, today), request.query_params.get("head")
        ),
    )


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
def monthly_summary(request: Request) -> Response | HttpResponse:
    def build(today: Any) -> Report:
        params = dict(request.query_params.items())
        if not params.get("from"):  # default: the last twelve months, this one included
            index = today.year * 12 + today.month - 1 - 11
            params["from"] = datetime.date(index // 12, index % 12 + 1, 1).isoformat()
        return accounts.monthly_summary(read_period(params, today))

    return respond(request, build)


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
def income_expenses(request: Request) -> Response | HttpResponse:
    return respond(
        request, lambda today: month.income_expenses(read_period(request.query_params, today))
    )


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
def cost_per_box(request: Request) -> Response | HttpResponse:
    return respond(
        request, lambda today: month.cost_per_box(read_period(request.query_params, today))
    )


def _last_month(today: Any) -> Any:
    return carryover.previous_month(today.replace(day=1))


@api_view(["GET", "PUT"])
@permission_classes([HasPermission("reports.view", write="reports.carry_over_edit")])
def carry_over(request: Request) -> Response | HttpResponse:
    """GET: the carry-over for a month (reports.view). PUT: the stock left (Owner only: the guard
    needs reports.carry_over_edit and the service checks again)."""
    if request.method == "PUT":
        farm = request._request.farm  # type: ignore[attr-defined]
        today = farm_today(farm)
        data = request.data if isinstance(request.data, dict) else {}
        try:
            when = carryover.parse_month(data.get("month"))
            carryover.set_stock(
                actor=request.user,
                month=when,
                eggs=data.get("eggs") or {},
                feed=data.get("feed"),
                today=today,
            )
        except ReportError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"month": f"{when:%Y-%m}", "saved": True})

    def build(today: Any) -> Report:
        raw = request.query_params.get("month")
        when = carryover.parse_month(raw) if raw else _last_month(today)
        return month.carry_over_report(when, request.query_params.get("bags"))

    return respond(request, build)


@api_view(["GET"])
@permission_classes([HasPermission("reports.view")])
def dashboard(request: Request) -> Response:
    """FR-RP1: every dashboard figure in one request."""
    farm = request._request.farm  # type: ignore[attr-defined]
    q = request.query_params
    try:
        as_of = read_as_of(q, farm_today(farm))
        period = q.get("period", "month")
        start = _opt_date(q.get("from"), "From")
        end = _opt_date(q.get("to"), "To")
        span = dash.resolve(period, as_of, start, end)
        return Response(dash.build(span, as_of, period=period))
    except ReportError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


def _opt_date(value: Any, what: str) -> Any:
    if not value:
        return None
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise ReportError(f"{what} must be YYYY-MM-DD") from exc
