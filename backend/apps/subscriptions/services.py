"""The subscription state machine (SRS 18.2). ONE place writes ``Farm.status``: this module.

The truth is ``effective_state(sub, now)``, worked out from the dates, so a farm is read-only the
moment it has to be even if no scheduled job ran. ``evaluate`` only writes that truth back (and
into the platform audit log) so the stored column and the screens agree.
"""

from __future__ import annotations

import datetime
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.farms.models import Farm

from .models import FarmUsage, Plan, PlanFeature, PlatformAuditEvent, Subscription

TRIAL, ACTIVE, PAST_DUE, SUSPENDED, CANCELLED = (
    Subscription.TRIAL,
    Subscription.ACTIVE,
    Subscription.PAST_DUE,
    Subscription.SUSPENDED,
    Subscription.CANCELLED,
)
STATES = (TRIAL, ACTIVE, PAST_DUE, SUSPENDED, CANCELLED)

# Explicit events (somebody does something). The clock drives the others (trial end, due date,
# grace over, end of a paid period with a cancel pending): see ``effective_state``.
PAY, CANCEL, OP_SUSPEND, OP_REACTIVATE, EXTEND_TRIAL = (
    "pay",
    "cancel",
    "operator_suspend",
    "operator_reactivate",
    "extend_trial",
)
EVENTS = (PAY, CANCEL, OP_SUSPEND, OP_REACTIVATE, EXTEND_TRIAL)

# Which states accept which explicit event. Anything not listed is refused (SRS 18.2).
ALLOWED: dict[str, frozenset[str]] = {
    PAY: frozenset(STATES),
    CANCEL: frozenset({TRIAL, ACTIVE, PAST_DUE, SUSPENDED}),
    OP_SUSPEND: frozenset({TRIAL, ACTIVE, PAST_DUE}),
    OP_REACTIVATE: frozenset({SUSPENDED}),
    EXTEND_TRIAL: frozenset({TRIAL, SUSPENDED}),
}

FARM_STATUS = {
    TRIAL: Farm.Status.ACTIVE,
    ACTIVE: Farm.Status.ACTIVE,
    PAST_DUE: Farm.Status.ACTIVE,
    SUSPENDED: Farm.Status.SUSPENDED,
    CANCELLED: Farm.Status.CANCELLED,
}

# SRS 18.1 placeholders. Prices are not stored: the operator types the amount on each invoice.
DEFAULT_PLANS: list[dict[str, Any]] = [
    {
        "code": "trial",
        "name": "Trial",
        "max_people": 2,
        "sort": 1,
        "features": {
            "purchases": "on",
            "custom_roles": "off",
            "two_step": "optional",
            "own_domain": "off",
            "export": "on",
        },
    },
    {
        "code": "basic",
        "name": "Basic",
        "max_people": 3,
        "sort": 2,
        "features": {
            "purchases": "off",
            "custom_roles": "off",
            "two_step": "optional",
            "own_domain": "off",
            "export": "on",
        },
    },
    {
        "code": "standard",
        "name": "Standard",
        "max_people": 6,
        "sort": 3,
        "features": {
            "purchases": "on",
            "custom_roles": "off",
            "two_step": "required_owner",
            "own_domain": "off",
            "export": "on",
        },
    },
    {
        "code": "business",
        "name": "Business",
        "max_people": 15,
        "sort": 4,
        "features": {
            "purchases": "on",
            "custom_roles": "on",
            "two_step": "required_owner",
            "own_domain": "on",
            "export": "on",
        },
    },
]


class SubscriptionError(Exception):
    """A refused move: the message says why, in words an operator or Owner can act on."""


def ensure_default_plans() -> None:
    """Idempotent. Creates what is missing and never overwrites what the operator edited."""
    for spec in DEFAULT_PLANS:
        plan, _ = Plan.objects.get_or_create(
            code=spec["code"],
            defaults={"name": spec["name"], "max_people": spec["max_people"], "sort": spec["sort"]},
        )
        for key, value in spec["features"].items():
            PlanFeature.objects.get_or_create(plan=plan, key=key, defaults={"value": value})


def platform_audit(
    actor: Any, action: str, farm: Farm | None, before: Any = None, after: Any = None
) -> PlatformAuditEvent:
    return PlatformAuditEvent.objects.create(
        actor=actor if getattr(actor, "pk", None) else None,
        farm=farm,
        action=action,
        before=before,
        after=after,
    )


def _snapshot(sub: Subscription) -> dict[str, Any]:
    def when(v: datetime.datetime | None) -> str | None:
        return v.isoformat() if v else None

    return {
        "plan": sub.plan.code,
        "state": sub.state,
        "trial_ends_at": when(sub.trial_ends_at),
        "period_end": when(sub.period_end),
        "cancel_at_period_end": sub.cancel_at_period_end,
        "on_hold": sub.on_hold,
    }


def start_trial(farm: Farm, *, now: datetime.datetime | None = None) -> Subscription:
    """Every farm starts a Trial in the transaction that creates it (plan decision 6)."""
    now = now or timezone.now()
    ensure_default_plans()
    plan = Plan.objects.get(code="trial")
    sub = Subscription.objects.create(
        farm=farm,
        plan=plan,
        state=TRIAL,
        trial_ends_at=now + datetime.timedelta(days=plan.period_days),
        state_changed_at=now,
    )
    FarmUsage.objects.get_or_create(farm=farm)
    platform_audit(None, "subscription.trial_started", farm, after=_snapshot(sub))
    return sub


def effective_state(sub: Subscription, now: datetime.datetime) -> str:
    """What the farm's state IS at ``now``, from the dates alone."""
    if sub.state == CANCELLED:
        return CANCELLED
    if sub.on_hold:
        return SUSPENDED
    if sub.period_end is None:  # never paid: still on the trial
        if sub.trial_ends_at is not None and now <= sub.trial_ends_at:
            return TRIAL
        return SUSPENDED
    if now <= sub.period_end:
        return ACTIVE
    if sub.cancel_at_period_end:
        return CANCELLED
    if now <= sub.period_end + datetime.timedelta(days=sub.plan.grace_days):
        return PAST_DUE
    return SUSPENDED


def _lock(farm: Farm | int) -> Subscription:
    farm_id = farm if isinstance(farm, int) else farm.pk
    return (
        Subscription.objects.select_for_update().select_related("plan", "farm").get(farm_id=farm_id)
    )


def _write_state(
    sub: Subscription,
    new: str,
    now: datetime.datetime,
    actor: Any,
    action: str,
    before: dict[str, Any],
) -> None:
    """The only writer of ``Farm.status``."""
    if new != sub.state:
        sub.state = new
        sub.state_changed_at = now
    if new == CANCELLED and sub.cancelled_at is None:
        sub.cancelled_at = now
    sub.save()
    Farm.objects.filter(pk=sub.farm_id).update(status=FARM_STATUS[new])
    platform_audit(actor, action, sub.farm, before=before, after=_snapshot(sub))


def current_state(farm: Farm | int, now: datetime.datetime | None = None) -> str | None:
    """Read-only answer for guards and screens; ``None`` if the farm has no subscription."""
    now = now or timezone.now()
    farm_id = farm if isinstance(farm, int) else farm.pk
    sub = Subscription.objects.select_related("plan").filter(farm_id=farm_id).first()
    return effective_state(sub, now) if sub else None


@transaction.atomic
def evaluate(farm: Farm | int, *, now: datetime.datetime | None = None) -> str:
    """Write the effective state back if the clock moved it. Idempotent."""
    now = now or timezone.now()
    sub = _lock(farm)
    new = effective_state(sub, now)
    if new != sub.state:
        before = _snapshot(sub)
        _write_state(sub, new, now, None, "subscription.state", before)
    return new


def evaluate_all(*, now: datetime.datetime | None = None) -> int:
    """For the scheduled job (M10). Returns how many farms changed."""
    now = now or timezone.now()
    changed = 0
    for farm_id in Subscription.objects.values_list("farm_id", flat=True):
        before = Subscription.objects.get(farm_id=farm_id).state
        if evaluate(farm_id, now=now) != before:
            changed += 1
    return changed


def _refuse_unless_allowed(event: str, state: str) -> None:
    if state not in ALLOWED[event]:
        raise SubscriptionError(f"Cannot {event.replace('_', ' ')}: the farm is {state}.")


@transaction.atomic
def record_payment(
    farm: Farm | int,
    *,
    plan_code: str | None = None,
    actor: Any = None,
    now: datetime.datetime | None = None,
    periods: int = 1,
) -> Subscription:
    """A payment arrived (the operator records it by hand): Active, paid for ``periods`` more.

    A renewal inside a paid period extends from its end; otherwise the new period starts now. An
    operator hold stays: payment does not undo a suspension made on purpose."""
    now = now or timezone.now()
    if periods < 1:
        raise SubscriptionError("Periods must be at least 1.")
    sub = _lock(farm)
    state = effective_state(sub, now)
    _refuse_unless_allowed(PAY, state)
    before = _snapshot(sub)
    if plan_code is not None:
        try:
            sub.plan = Plan.objects.get(code=plan_code, is_active=True)
        except Plan.DoesNotExist as exc:
            raise SubscriptionError(f"There is no active plan '{plan_code}'.") from exc
    if sub.plan.code == "trial":
        raise SubscriptionError("A payment needs a paid plan, not the trial.")
    start = sub.period_end if sub.period_end and sub.period_end > now and state == ACTIVE else now
    sub.period_start = start
    sub.period_end = start + datetime.timedelta(days=sub.plan.period_days * periods)
    sub.cancel_at_period_end = False
    sub.cancelled_at = None
    if sub.next_plan_id == sub.plan_id:
        sub.next_plan = None
    sub.state = state if state != CANCELLED else SUSPENDED  # let the clock decide below
    new = effective_state(sub, now)
    _write_state(sub, new, now, actor, "subscription.payment", before)
    return sub


@transaction.atomic
def cancel(
    farm: Farm | int, *, actor: Any = None, now: datetime.datetime | None = None
) -> Subscription:
    """Trial: at once. Paid and in the paid period: at its end. Otherwise at once (FR-B4)."""
    now = now or timezone.now()
    sub = _lock(farm)
    state = effective_state(sub, now)
    _refuse_unless_allowed(CANCEL, state)
    before = _snapshot(sub)
    if state in (ACTIVE,) and sub.period_end and sub.period_end > now:
        sub.cancel_at_period_end = True
        _write_state(sub, state, now, actor, "subscription.cancel_scheduled", before)
    else:
        sub.state = CANCELLED
        sub.cancel_at_period_end = False
        _write_state(sub, CANCELLED, now, actor, "subscription.cancelled", before)
    return sub


@transaction.atomic
def keep(
    farm: Farm | int, *, actor: Any = None, now: datetime.datetime | None = None
) -> Subscription:
    """Undo a cancel that has not happened yet."""
    now = now or timezone.now()
    sub = _lock(farm)
    if not sub.cancel_at_period_end or effective_state(sub, now) == CANCELLED:
        raise SubscriptionError("There is no pending cancellation to undo.")
    before = _snapshot(sub)
    sub.cancel_at_period_end = False
    _write_state(sub, effective_state(sub, now), now, actor, "subscription.cancel_undone", before)
    return sub


@transaction.atomic
def operator_suspend(
    farm: Farm | int, *, actor: Any, now: datetime.datetime | None = None
) -> Subscription:
    now = now or timezone.now()
    sub = _lock(farm)
    _refuse_unless_allowed(OP_SUSPEND, effective_state(sub, now))
    before = _snapshot(sub)
    sub.on_hold = True
    _write_state(sub, SUSPENDED, now, actor, "subscription.suspended_by_operator", before)
    return sub


@transaction.atomic
def operator_reactivate(
    farm: Farm | int, *, actor: Any, now: datetime.datetime | None = None
) -> Subscription:
    """Lift a hold. If the dates still say Suspended (nothing paid), the farm stays suspended."""
    now = now or timezone.now()
    sub = _lock(farm)
    _refuse_unless_allowed(OP_REACTIVATE, effective_state(sub, now))
    if not sub.on_hold:
        raise SubscriptionError(
            "Nothing to reactivate: the farm is suspended for non-payment. Record a payment "
            "or extend the trial."
        )
    before = _snapshot(sub)
    sub.on_hold = False
    new = effective_state(sub, now)
    if new == SUSPENDED:
        raise SubscriptionError(
            "The hold is not the reason: the trial or the paid period has run out. Record a "
            "payment or extend the trial."
        )
    _write_state(sub, new, now, actor, "subscription.reactivated", before)
    return sub


@transaction.atomic
def extend_trial(
    farm: Farm | int, *, days: int, actor: Any, now: datetime.datetime | None = None
) -> Subscription:
    """More trial days (operator). Only a farm that never paid can have a trial."""
    now = now or timezone.now()
    if days < 1 or days > 365:
        raise SubscriptionError("Extend by 1 to 365 days.")
    sub = _lock(farm)
    _refuse_unless_allowed(EXTEND_TRIAL, effective_state(sub, now))
    if sub.period_end is not None:
        raise SubscriptionError("This farm has paid before; it has no trial to extend.")
    before = _snapshot(sub)
    base = max(now, sub.trial_ends_at or now)
    sub.trial_ends_at = base + datetime.timedelta(days=days)
    _write_state(sub, effective_state(sub, now), now, actor, "subscription.trial_extended", before)
    return sub
