"""Support access (SRS 17.7): the Owner allows the platform operator to LOOK at the farm for a
set time. The operator holds no membership; a request is served only while the farm has an
active grant, only GET, and every operator request is written to THIS farm's audit log with the
operator's name. The operator's entry screen is built in M9; the token exchange below is the
API it will use."""

from __future__ import annotations

import datetime
from typing import Any

from django.core import signing
from django.utils import timezone

from apps.accounts.codes import VIEW_CODES
from apps.approvals.services import require_owner
from apps.audit import services as audit
from apps.farms.context import require_farm_id

from .models import Person, SupportAccessGrant
from .services import UserError

DEFAULT_HOURS = 24
MAX_HOURS = 72
TOKEN_SECONDS = 60
_SALT = "farmledger.support-enter"

# What an operator may read: everything an Admin sees (every view code and the people list).
SUPPORT_CODES: frozenset[str] = frozenset(VIEW_CODES) | {"users.view"}


def active_grant(farm_id: int) -> SupportAccessGrant | None:
    return (
        SupportAccessGrant.objects.filter(
            farm_id=farm_id, ended_at__isnull=True, ends_at__gt=timezone.now()
        )
        .order_by("-ends_at")
        .first()
    )


def grant_is_valid(grant_id: Any, farm_id: int) -> SupportAccessGrant | None:
    grant = SupportAccessGrant.objects.filter(
        pk=grant_id or 0, farm_id=farm_id, ended_at__isnull=True, ends_at__gt=timezone.now()
    ).first()
    return grant


def allow(*, actor: Any, hours: Any = None) -> SupportAccessGrant:
    require_owner(actor, when_read_only=True)  # a suspended farm may still ask for help
    try:
        span = int(hours) if hours not in (None, "") else DEFAULT_HOURS
    except (TypeError, ValueError) as exc:
        raise UserError("Hours must be a whole number") from exc
    if not 1 <= span <= MAX_HOURS:
        raise UserError(f"Allow support for 1 to {MAX_HOURS} hours")
    farm_id = require_farm_id()
    if active_grant(farm_id) is not None:
        raise UserError("Support access is already on. End it first to change the time.")
    now = timezone.now()
    grant = SupportAccessGrant.objects.create(
        farm_id=farm_id,
        granted_by=actor,
        starts_at=now,
        ends_at=now + datetime.timedelta(hours=span),
    )
    audit.record(actor, "support.allow", "SupportAccessGrant", grant.pk, None, {"hours": span})
    return grant


def end(*, actor: Any) -> SupportAccessGrant:
    require_owner(actor, when_read_only=True)  # a suspended farm may still ask for help
    grant = active_grant(require_farm_id())
    if grant is None:
        raise UserError("Support access is not on")
    grant.ended_at = timezone.now()
    grant.save(update_fields=["ended_at"])
    audit.record(actor, "support.end", "SupportAccessGrant", grant.pk)
    return grant


# --- the operator's way in (platform address -> farm address) -----------------------------------


def make_token(*, operator: Person, farm_id: int) -> str:
    """Platform side: a short-lived signed token for ONE operator and ONE farm, issued only
    while that farm has an active grant."""
    if not (operator.is_platform and operator.is_active):
        raise UserError("Only a platform operator can enter a farm for support")
    grant = active_grant(farm_id)
    if grant is None:
        raise UserError("This farm has not allowed support access")
    return signing.dumps({"op": operator.pk, "farm": farm_id, "grant": grant.pk}, salt=_SALT)


def redeem_token(token: Any, farm_id: int) -> tuple[Person, SupportAccessGrant]:
    """Farm side: check the token and the grant; a bad, old, other-farm or ended token is the
    same plain refusal."""
    refused = UserError("Support access is not available")
    try:
        data = signing.loads(str(token or ""), salt=_SALT, max_age=TOKEN_SECONDS)
    except signing.BadSignature as exc:
        raise refused from exc
    if data.get("farm") != farm_id:
        raise refused
    grant = grant_is_valid(data.get("grant"), farm_id)
    operator = Person.objects.filter(pk=data.get("op"), is_platform=True, is_active=True).first()
    if grant is None or operator is None:
        raise refused
    return operator, grant
