"""Which documents count at a date: the approved ones.

A reversal entry carries the date of the entry it undoes, so a reversed document nets to
nothing on its own date and is left out here (status "reversed"). That keeps a document-based
total and the journal in step for any date. The reversal itself is listed apart in the day
summary.
"""

from __future__ import annotations

import datetime
from typing import Any

from apps.approvals.models import Status


def live(qs: Any, *, as_of: datetime.date | None = None, day: datetime.date | None = None) -> Any:
    """Approved documents dated up to ``as_of``, or exactly on ``day``."""
    assert (as_of is None) != (day is None)
    dated = {"doc_date__lte": as_of} if as_of else {"doc_date": day}
    return qs.filter(status=Status.APPROVED, **dated)
