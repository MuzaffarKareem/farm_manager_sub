"""The shape every report shares: one declaration gives the screen, the CSV and the print header.

Reports are read-only (SRS 16): they only ever run SELECTs, from approved documents or the
journal, inside the request's farm (row-level security and the scoped managers apply as always).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

ZERO = Decimal("0.00")


class ReportError(Exception):
    """A bad filter (dates, unknown option). Answered with HTTP 400."""


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    kind: str = "text"  # text | money | int | date | rate


@dataclass
class Section:
    """A further table under the main one (the day summary is mostly sections)."""

    title: str
    columns: list[Column]
    rows: list[dict[str, Any]]
    totals: dict[str, Any] | None = None


@dataclass
class Report:
    key: str
    title: str
    basis: str  # one line saying where the numbers come from
    columns: list[Column]
    rows: list[dict[str, Any]]
    totals: dict[str, Any] | None = None
    period: tuple[datetime.date, datetime.date] | None = None
    as_of: datetime.date | None = None
    sections: list[Section] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


def money(value: Decimal) -> str:
    """Exact two-decimal text; a zero is always "0.00", never "-0.00"."""
    return f"{abs(value) if value == 0 else value:.2f}"


def cell(value: Any) -> Any:
    """JSON form of one value: money as exact text, dates as ISO text."""
    if isinstance(value, Decimal):
        return money(value)
    if isinstance(value, datetime.date):
        return value.isoformat()
    return value
