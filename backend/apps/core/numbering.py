"""Document numbers ``TYPE-YYYYMMDD-NNN``, gap-free per farm, type and day (rule 15)."""

from __future__ import annotations

import datetime

from django.db import connection, transaction
from django.utils import timezone

from apps.farms.context import require_farm_id


def next_document_number(doc_type: str, day: datetime.date | None = None) -> str:
    """Take the next number. Must run inside the document's own transaction.

    A single INSERT ... ON CONFLICT DO UPDATE takes the row lock and holds it until the
    transaction ends, so two writers queue up and a rolled-back document gives its number back.
    """
    farm_id = require_farm_id()
    day = day or timezone.localdate()
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO core_documentsequence (farm_id, doc_type, day, last_number)
            VALUES (%s, %s, %s, 1)
            ON CONFLICT (farm_id, doc_type, day)
            DO UPDATE SET last_number = core_documentsequence.last_number + 1
            RETURNING last_number
            """,
            [farm_id, doc_type, day],
        )
        number = cursor.fetchone()[0]
    return f"{doc_type}-{day:%Y%m%d}-{number:03d}"
