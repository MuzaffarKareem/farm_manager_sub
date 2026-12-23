"""CSV download of a report (SRS 16). Plain numbers; spreadsheet formulas are neutralised."""

from __future__ import annotations

import csv
from typing import Any

from django.http import HttpResponse

from .report import Report, cell

_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")


def safe(value: Any) -> Any:
    """A text cell that starts like a formula gets a leading quote so a spreadsheet shows it as
    text. Numbers are written by us as plain digits and never need it."""
    if isinstance(value, str) and value.startswith(_DANGEROUS):
        return "'" + value
    return value


def to_csv(report: Report) -> HttpResponse:
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{report.key}.csv"'
    writer = csv.writer(response)
    writer.writerow([safe(c.label) for c in report.columns])
    for row in report.rows:
        writer.writerow([safe(_plain(cell(row.get(c.key)))) for c in report.columns])
    if report.totals is not None:
        writer.writerow([safe(_plain(cell(report.totals.get(c.key)))) for c in report.columns])
    return response


def _plain(value: Any) -> Any:
    return "" if value is None else value
