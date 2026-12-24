"""The audit-log browser (FR-U-18): read-only, newest first, filtered by date, user and text.
Each farm sees only its own log (row-level security); nothing here can change a row."""

from __future__ import annotations

import datetime
from typing import Any

from django.db.models import Q, TextField
from django.db.models.functions import Cast
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.api.permissions import HasPermission
from apps.accounts.models import Membership

from .models import AuditEvent

MAX_PAGE_SIZE = 200


def _day(raw: str | None, end: bool) -> datetime.datetime | None:
    if not raw:
        return None
    try:
        day = datetime.date.fromisoformat(raw)
    except ValueError:
        return None
    if end:
        day += datetime.timedelta(days=1)
    return datetime.datetime.combine(day, datetime.time.min, tzinfo=timezone.get_current_timezone())


def _int(raw: str | None, default: int, low: int, high: int) -> int:
    try:
        return min(max(int(raw or default), low), high)
    except ValueError:
        return default


@api_view(["GET"])
@permission_classes([HasPermission("audit.view")])
def audit_log(request: Request) -> Response:
    q = request.query_params
    rows = AuditEvent.objects.select_related("actor").order_by("-created_at", "-id")
    start, end = _day(q.get("from"), False), _day(q.get("to"), True)
    if start:
        rows = rows.filter(created_at__gte=start)
    if end:
        rows = rows.filter(created_at__lt=end)
    who = (q.get("user") or "").strip().lower()
    if who:
        ids = list(
            Membership.objects.filter(farm_username__icontains=who).values_list(
                "person_id", flat=True
            )
        )
        cond = Q(actor_id__in=ids) | Q(actor__login_name__icontains=who)
        if "system".startswith(who):
            cond |= Q(actor__isnull=True)
        rows = rows.filter(cond)
    text = (q.get("q") or "").strip()
    if text:
        rows = rows.annotate(
            before_text=Cast("before", TextField()), after_text=Cast("after", TextField())
        ).filter(
            Q(action__icontains=text)
            | Q(object_type__icontains=text)
            | Q(object_id__icontains=text)
            | Q(before_text__icontains=text)
            | Q(after_text__icontains=text)
        )
    size = _int(q.get("page_size"), 50, 1, MAX_PAGE_SIZE)
    total = rows.count()
    pages = max(1, -(-total // size))
    page = _int(q.get("page"), 1, 1, pages)
    names = dict(Membership.objects.values_list("person_id", "farm_username"))
    out: list[dict[str, Any]] = []
    for e in rows[(page - 1) * size : page * size]:
        if e.actor is None:
            who_name = "System"
        elif e.actor_id in names:
            who_name = names[e.actor_id]
        elif e.actor.is_platform:
            who_name = f"Support: {e.actor.login_name}"
        else:
            who_name = "Former member"
        out.append(
            {
                "id": e.pk,
                "at": e.created_at.isoformat(),
                "user": who_name,
                "action": e.action,
                "object_type": e.object_type,
                "object_id": e.object_id,
                "before": e.before,
                "after": e.after,
            }
        )
    return Response({"rows": out, "page": page, "pages": pages, "page_size": size, "total": total})
