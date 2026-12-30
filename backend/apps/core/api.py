"""Small helpers shared by API views. Views hold no business logic (SRS 3.2)."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from django.db import transaction
from rest_framework import status
from rest_framework.response import Response

from apps.accounts.services import NotMember
from apps.subscriptions.guards import NotWritable


def body(request: Any) -> dict[str, Any]:
    """The JSON body as a plain dict (form posts are flattened; JSON lists stay lists)."""
    data = request.data
    if hasattr(data, "dict") and hasattr(data, "getlist"):  # a QueryDict from a form post
        return dict(data.dict())
    return dict(data) if isinstance(data, dict) else {}


def handled(
    *client_errors: type[Exception], conflict: tuple[type[Exception], ...] = ()
) -> Callable:  # type: ignore[type-arg]
    """Map service errors to answers: not a member 403, conflict 409, listed errors 400."""

    def decorator(view: Callable[..., Response]) -> Callable[..., Response]:
        @wraps(view)
        def inner(*args: Any, **kwargs: Any) -> Response:
            try:
                # Everything the view did is undone when it ends in a handled error, so a
                # failed create-and-approve never leaves the just-created document behind.
                with transaction.atomic():
                    return view(*args, **kwargs)
            except NotWritable as exc:
                return Response(
                    {"detail": str(exc), "code": "farm_read_only"},
                    status=status.HTTP_403_FORBIDDEN,
                )
            except NotMember as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
            except conflict as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
            except client_errors as exc:
                from apps.approvals.services import NotOwner

                code = (
                    status.HTTP_403_FORBIDDEN
                    if isinstance(exc, NotOwner)
                    else status.HTTP_400_BAD_REQUEST
                )
                return Response({"detail": str(exc)}, status=code)

        return inner

    return decorator


def idempotent(view: Callable[..., Response]) -> Callable[..., Response]:
    """Rule 7: a POST that creates a financial document needs an ``Idempotency-Key`` header.

    The claim lives in the request's own transaction, so a failed request leaves no key behind.
    A retry replays the saved answer; two simultaneous identical requests create one document
    (the second waits on the unique key, then replays).
    """
    import hashlib
    import json

    from apps.core.idempotency import claim

    @wraps(view)
    def inner(request: Any, *args: Any, **kwargs: Any) -> Response:
        if request.method != "POST":
            return view(request, *args, **kwargs)
        key = request.headers.get("Idempotency-Key", "").strip()
        if not key or len(key) > 100:
            return Response(
                {"detail": "An Idempotency-Key header (up to 100 characters) is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        digest = hashlib.sha256(
            (request.path + json.dumps(body(request), sort_keys=True, default=str)).encode()
        ).hexdigest()
        record, created = claim(request.user, key, digest)
        if not created:
            if record.request_hash != digest:
                return Response(
                    {"detail": "This Idempotency-Key was used for a different request."},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            if record.response_status is None:
                return Response(
                    {"detail": "Still being processed."}, status=status.HTTP_409_CONFLICT
                )
            return Response(record.response_body, status=record.response_status)
        response = view(request, *args, **kwargs)
        if 200 <= response.status_code < 300:
            record.response_status = response.status_code
            record.response_body = response.data
            record.save()
        else:  # a failed attempt does not use up the key
            record.delete()
        return response

    return inner


def approve_if_owner(request: Any, doc: Any) -> Any:
    """The Owner's own entry is created and approved in one step (FR-A6, rule 5). The flag
    ``approve_now`` is ignored for anyone else, so an Admin's entry stays pending."""
    from apps.accounts.models import Membership
    from apps.approvals import services as approvals

    if (
        body(request).get("approve_now")
        and Membership.objects.filter(
            person=request.user, role=Membership.Role.OWNER, is_active=True
        ).exists()
    ):
        return approvals.approve(doc, actor=request.user)
    return doc


def parse_date(value: Any, error: type[Exception], what: str = "Date") -> Any:
    import datetime

    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise error(f"{what} must be YYYY-MM-DD") from exc
