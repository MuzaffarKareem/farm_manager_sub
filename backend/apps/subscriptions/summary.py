"""What a farm's screens say about its subscription: the banner (SRS 18.2) and the Owner's page
(FR-B7). Reads only; the state itself comes from ``services.effective_state``."""

from __future__ import annotations

import datetime
import math
from typing import Any

from django.utils import timezone

from . import billing, cycle
from . import services as s
from .models import FarmUsage, Plan, Subscription, SubscriptionInvoice, SubscriptionPayment


def _day(value: datetime.datetime | None) -> str | None:
    return timezone.localtime(value).date().isoformat() if value else None


def summary(farm_id: int, *, now: datetime.datetime | None = None) -> dict[str, Any] | None:
    """Facts about the subscription for the farm's own screens; ``None`` if it has none."""
    now = now or timezone.now()
    sub = Subscription.objects.select_related("plan").filter(farm_id=farm_id).first()
    if sub is None:
        return None
    state = s.effective_state(sub, now)
    days_left = None
    if state == s.TRIAL and sub.trial_ends_at:
        days_left = max(0, math.ceil((sub.trial_ends_at - now).total_seconds() / 86400))
    pay_by = None
    if state == s.PAST_DUE and sub.period_end:
        pay_by = _day(sub.period_end + datetime.timedelta(days=sub.plan.grace_days))
    bills = cycle.open_bills(farm_id)
    first = bills[0] if bills else None
    return {
        "open_bill": {
            "number": first.number,
            "amount": f"{billing.outstanding(first):.2f}",
            "due_date": first.due_date.isoformat() if first.due_date else None,
        }
        if first
        else None,
        "state": state,
        "plan": sub.plan.name,
        "days_left": days_left,
        "trial_ends": _day(sub.trial_ends_at) if sub.period_end is None else None,
        "paid_until": _day(sub.period_end),
        "pay_by": pay_by,
        "cancel_pending": bool(sub.cancel_at_period_end and state != s.CANCELLED),
    }


def banner(info: dict[str, Any] | None, role: str) -> str | None:
    """The line shown on every screen, or ``None`` (SRS 18.2 table). Owner sees the money
    detail; the others only that the farm is read-only."""
    if info is None:
        return "This farm has no subscription, so it is read-only."
    state = info["state"]
    owner = role == "owner"
    bill = info.get("open_bill")
    live = state in (s.TRIAL, s.ACTIVE)
    if bill and owner and live and not info["cancel_pending"]:
        due = f" by {bill['due_date']}" if bill["due_date"] else ""
        return f"Please pay bill {bill['number']} ({bill['amount']}){due}."
    if state == s.TRIAL:
        left = info["days_left"]
        return f"Trial: {left} day{'s' if left != 1 else ''} left."
    if state == s.PAST_DUE and owner:
        return f"Payment is overdue. Please pay by {info['pay_by']} to keep the farm open."
    if state == s.SUSPENDED:
        return (
            "This farm is read-only until payment is recorded. You can still view, print and "
            "export."
        )
    if state == s.CANCELLED:
        return "This farm's subscription is cancelled. Export your data, or come back by paying."
    if info["cancel_pending"] and owner:
        return f"Your subscription is set to end on {info['paid_until']}."
    return None


def page(farm_id: int, *, now: datetime.datetime | None = None) -> dict[str, Any]:
    """The Owner's Subscription page: plan, people, invoices and payments of THIS farm only."""
    from apps.accounts.features import features_of
    from apps.accounts.models import Membership
    from apps.accounts.seats import open_invitations, seat_limit

    info = summary(farm_id, now=now) or {"state": None}
    usage = FarmUsage.objects.filter(farm_id=farm_id).first()
    invoices = SubscriptionInvoice.objects.filter(farm_id=farm_id).select_related(
        "plan", "credit_for"
    )
    payments = SubscriptionPayment.objects.filter(farm_id=farm_id).select_related("invoice")
    row = cycle.platform_settings()
    sub = Subscription.objects.select_related("plan", "next_plan").filter(farm_id=farm_id).first()
    plans = Plan.objects.filter(is_active=True, price__isnull=False).exclude(code="trial")
    return {
        **info,
        "pay_instructions": row.pay_instructions,
        "currency": row.currency,
        "seller": {"name": row.seller_name, "details": row.seller_details},
        "plan_code": sub.plan.code if sub else None,
        "next_plan": sub.next_plan.name if sub and sub.next_plan else None,
        "plans": [
            {
                "code": p.code,
                "name": p.name,
                "price": f"{p.price:.2f}",
                "max_people": p.max_people,
                "period_days": p.period_days,
            }
            for p in plans.order_by("sort")
        ],
        "people": usage.people if usage else 0,
        "people_limit": seat_limit(farm_id),
        "waiting_invitations": open_invitations().count(),
        "members": Membership.objects.filter(is_active=True).count(),
        "features": features_of(farm_id),
        "invoices": [
            {
                "number": i.number,
                "kind": i.kind,
                "plan": i.plan.name if i.plan else "",
                "amount": f"{i.amount:.2f}",
                "due_date": i.due_date.isoformat() if i.due_date else None,
                "for": i.credit_for.number if i.credit_for else None,
                "outstanding": f"{billing.outstanding(i):.2f}" if i.kind == "invoice" else None,
                "date": _day(i.created_at),
            }
            for i in invoices.order_by("-seq")
        ],
        "payments": [
            {
                "invoice": p.invoice.number,
                "kind": p.kind,
                "amount": f"{p.amount:.2f}",
                "paid_on": p.paid_on.isoformat(),
                "method": p.get_method_display(),
                "reference": p.reference,
            }
            for p in payments.order_by("-id")
        ],
    }
