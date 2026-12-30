"""The billing cycle (M11): renewal bills and the Owner's choice of plan.

A bill is only a record; money is still entered by hand (FR-B6) and the plan switches when its
bill is paid. Lock order: the invoices' advisory locks, the subscription row, then numbering.
"""

from __future__ import annotations

import datetime
from typing import Any

from django.db import transaction
from django.utils import timezone

from . import billing as b
from . import services as s
from .models import Plan, PlatformSetting, Subscription, SubscriptionInvoice


def platform_settings() -> PlatformSetting:
    row, _ = PlatformSetting.objects.get_or_create(pk=1)
    return row


def open_bills(farm_id: int) -> list[SubscriptionInvoice]:
    rows = SubscriptionInvoice.objects.filter(
        farm_id=farm_id, kind=SubscriptionInvoice.INVOICE
    ).select_related("plan")
    return [i for i in rows.order_by("seq") if b.outstanding(i) > b.ZERO]


def _bill(
    sub: Subscription,
    plan: Plan,
    *,
    actor: Any,
    due: datetime.date,
    period_start: datetime.datetime | None,
) -> SubscriptionInvoice:
    return b.create_invoice(
        sub.farm,
        actor=actor,
        plan_code=plan.code,
        amount=plan.price,
        due_date=due,
        period_start=period_start,
    )


@transaction.atomic
def _issue_renewal(farm_id: int, now: datetime.datetime, lead_days: int) -> bool:
    sub = (
        Subscription.objects.select_for_update(of=("self",))
        .select_related("plan", "next_plan", "farm")
        .get(farm_id=farm_id)
    )
    if sub.period_end is None or sub.on_hold or sub.cancel_at_period_end:
        return False
    if s.effective_state(sub, now) == s.CANCELLED:
        return False
    if sub.period_end - datetime.timedelta(days=lead_days) > now:
        return False
    plan = sub.next_plan or sub.plan
    if plan.price is None or not plan.is_active or open_bills(farm_id):
        return False
    if SubscriptionInvoice.objects.filter(farm_id=farm_id, period_start=sub.period_end).exists():
        return False  # billed already, even if the operator has since credited it
    due = timezone.localtime(sub.period_end).date()
    _bill(sub, plan, actor=None, due=due, period_start=sub.period_end)
    return True


def run_billing(*, now: datetime.datetime | None = None) -> int:
    """The daily job: how many renewal bills it issued. Safe to run twice."""
    now = now or timezone.now()
    lead = platform_settings().invoice_lead_days
    ids = Subscription.objects.filter(period_end__isnull=False).values_list("farm_id", flat=True)
    return sum(_issue_renewal(farm_id, now, lead) for farm_id in ids)


def _people(farm_id: int) -> int:
    from apps.accounts.seats import seats_used

    return seats_used()


@transaction.atomic
def choose_plan(farm: Any, code: str, *, actor: Any, now: datetime.datetime | None = None) -> None:
    """The Owner picks a plan. Run inside the farm's context (it counts the farm's people).

    A farm inside its paid period gets it on the next bill; a trial, lapsed or cancelled farm is
    billed at once. An unpaid bill for another plan is credited and replaced."""
    now = now or timezone.now()
    farm_id = farm if isinstance(farm, int) else farm.pk
    plan = Plan.objects.filter(code=code, is_active=True).exclude(code="trial").first()
    if plan is None or plan.price is None:
        raise s.SubscriptionError("That plan is not available to choose.")
    used = _people(farm_id)
    if used > plan.max_people:
        raise s.SubscriptionError(
            f"{plan.name} allows {plan.max_people} people and {used} seats are in use. "
            "Deactivate people or revoke invitations first."
        )
    waiting = open_bills(farm_id)
    for bill in waiting:
        b._lock_row(b._INVOICE_LOCK, bill.pk)
    sub = (
        Subscription.objects.select_for_update(of=("self",))
        .select_related("plan", "next_plan", "farm")
        .get(farm_id=farm_id)
    )
    if sub.cancel_at_period_end:
        raise s.SubscriptionError("Keep your subscription first, then change the plan.")
    state = s.effective_state(sub, now)
    others = [i for i in waiting if i.plan_id != plan.pk]
    if any(b.paid(i) > b.ZERO for i in others):
        raise s.SubscriptionError(
            "Money is already recorded on your open bill. Please contact support to change plan."
        )
    period_start = others[-1].period_start if others else None
    for bill in others:
        b.create_credit_note(bill, actor=actor, amount=b.outstanding(bill), memo="Plan changed")
    before = {"next_plan": sub.next_plan.code if sub.next_plan else None}
    in_paid_period = state == s.ACTIVE and sub.period_end is not None
    sub.next_plan = None if in_paid_period and plan.pk == sub.plan_id else plan
    sub.save(update_fields=["next_plan"])
    s.platform_audit(
        actor, "subscription.plan_chosen", sub.farm, before=before, after={"next_plan": code}
    )
    already = len(others) < len(waiting)  # an open bill for this very plan exists
    if already or (in_paid_period and not others):
        return
    due = timezone.localtime(sub.trial_ends_at or now).date()
    due = max(due, timezone.localtime(now).date())
    if period_start is not None:
        due = timezone.localtime(period_start).date()
    _bill(sub, plan, actor=actor, due=due, period_start=period_start)
