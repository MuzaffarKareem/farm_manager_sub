"""Reading ``from`` / ``to`` / ``as_of`` filters. Dates are the farm's own calendar dates."""

from __future__ import annotations

import datetime
import zoneinfo
from collections.abc import Mapping
from typing import Any

from apps.farms.models import Farm

from .report import ReportError


def farm_today(farm: Farm) -> datetime.date:
    try:
        tz = zoneinfo.ZoneInfo(farm.time_zone)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        tz = zoneinfo.ZoneInfo("UTC")
    return datetime.datetime.now(tz).date()


def _date(value: Any, what: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise ReportError(f"{what} must be YYYY-MM-DD") from exc


def month_start(day: datetime.date) -> datetime.date:
    return day.replace(day=1)


def week_start(day: datetime.date) -> datetime.date:
    return day - datetime.timedelta(days=day.weekday())  # weeks start on Monday


def read_period(
    params: Mapping[str, Any], today: datetime.date
) -> tuple[datetime.date, datetime.date]:
    """``from`` and ``to`` (inclusive); default is this month up to today."""
    start = _date(params["from"], "From") if params.get("from") else month_start(today)
    end = _date(params["to"], "To") if params.get("to") else today
    if end < start:
        raise ReportError("To must not be before From")
    return start, end


def read_as_of(params: Mapping[str, Any], today: datetime.date) -> datetime.date:
    return _date(params["as_of"], "As of") if params.get("as_of") else today
