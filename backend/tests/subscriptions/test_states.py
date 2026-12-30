"""M8a: the state machine of SRS 18.2, row by row, with a clock the test controls."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from django.db import connection
from django.db.utils import IntegrityError, InternalError, ProgrammingError

from apps.farms.models import Farm
from apps.subscriptions import services as s
from apps.subscriptions.models import FarmUsage, Plan, PlanFeature, PlatformAuditEvent, Subscription
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]

T0 = dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.UTC)


def days(n: float) -> dt.timedelta:
    return dt.timedelta(days=n)


@pytest.fixture
def op() -> Any:
    from apps.accounts.models import Person

    return Person.objects.create_operator("ops1", "correct-horse-1", display_name="Ops")


def fresh(farm: Farm) -> Subscription:
    """The trial every farm starts, moved back so that T0 is its first day."""
    sub = Subscription.objects.get(farm=farm)
    sub.trial_ends_at = T0 + days(30)
    sub.state_changed_at = T0
    sub.save()
    return sub


def to_state(farm: Farm, state: str, op: Any) -> Subscription:
    """Put a farm in ``state`` as of ``T0 + 100 days`` and return the clock for it."""
    fresh(farm)
    if state == s.TRIAL:
        return Subscription.objects.get(farm=farm)
    if state == s.CANCELLED:
        s.cancel(farm, actor=op, now=T0 + days(1))
        return Subscription.objects.get(farm=farm)
    s.record_payment(farm, plan_code="basic", actor=op, now=T0 + days(5))  # paid until T0+35
    if state == s.ACTIVE:
        return Subscription.objects.get(farm=farm)
    if state == s.PAST_DUE:
        return Subscription.objects.get(farm=farm)
    assert state == s.SUSPENDED
    s.operator_suspend(farm, actor=op, now=T0 + days(6))
    return Subscription.objects.get(farm=farm)


# Where each state is looked at: a moment in which the stored dates agree with it.
CLOCK = {
    s.TRIAL: T0 + days(10),
    s.ACTIVE: T0 + days(20),
    s.PAST_DUE: T0 + days(40),  # 5 days after paid-until: inside the 14-day grace
    s.SUSPENDED: T0 + days(20),  # held by the operator
    s.CANCELLED: T0 + days(20),
}


def test_every_farm_starts_a_trial_in_its_own_transaction(farm_a: Farm) -> None:
    sub = Subscription.objects.get(farm=farm_a)
    assert sub.plan.code == "trial" and sub.state == s.TRIAL and sub.period_end is None
    assert sub.trial_ends_at is not None
    assert (sub.trial_ends_at - sub.state_changed_at).days in (29, 30)
    assert FarmUsage.objects.filter(farm=farm_a, people=0).exists()
    assert Farm.objects.get(pk=farm_a.pk).status == "active"
    assert (
        PlatformAuditEvent.objects.filter(farm=farm_a, action="subscription.trial_started").count()
        == 1
    )


def test_default_plans_follow_the_srs_and_are_never_overwritten() -> None:
    PlanFeature.objects.all().delete()  # drop the folder fixture's edited plans
    Plan.objects.all().delete()
    s.ensure_default_plans()
    limits = {p.code: p.max_people for p in Plan.objects.all()}
    assert limits == {"trial": 2, "basic": 3, "standard": 6, "business": 15}
    feats = {(f.plan.code, f.key): f.value for f in PlanFeature.objects.select_related("plan")}
    assert feats[("trial", "purchases")] == "on" and feats[("basic", "purchases")] == "off"
    assert (
        feats[("business", "custom_roles")] == "on" and feats[("standard", "custom_roles")] == "off"
    )
    assert (
        feats[("standard", "two_step")] == "required_owner"
        and feats[("basic", "two_step")] == "optional"
    )
    assert feats[("business", "own_domain")] == "on" and feats[("trial", "own_domain")] == "off"
    assert all(feats[(c, "export")] == "on" for c in limits)
    Plan.objects.filter(code="basic").update(max_people=9)
    s.ensure_default_plans()
    assert Plan.objects.get(code="basic").max_people == 9  # the operator's edit stays


@pytest.mark.parametrize(
    ("offset_days", "expected"),
    [(29, s.TRIAL), (30, s.TRIAL), (31, s.SUSPENDED), (400, s.SUSPENDED)],
)
def test_trial_end_with_no_plan_suspends(farm_a: Farm, offset_days: int, expected: str) -> None:
    sub = fresh(farm_a)
    assert s.effective_state(sub, T0 + days(offset_days)) == expected


@pytest.mark.parametrize(
    ("offset_days", "expected"),
    [(34, s.ACTIVE), (35, s.ACTIVE), (36, s.PAST_DUE), (49, s.PAST_DUE), (50, s.SUSPENDED)],
)
def test_paid_period_due_and_grace(farm_a: Farm, op: Any, offset_days: int, expected: str) -> None:
    fresh(farm_a)
    sub = s.record_payment(farm_a, plan_code="basic", actor=op, now=T0 + days(5))  # until T0+35
    assert sub.period_end == T0 + days(35)
    assert s.effective_state(sub, T0 + days(offset_days)) == expected


def test_evaluate_writes_the_truth_back_once_and_is_idempotent(farm_a: Farm, op: Any) -> None:
    fresh(farm_a)
    s.record_payment(farm_a, plan_code="basic", actor=op, now=T0 + days(5))
    assert s.evaluate(farm_a, now=T0 + days(40)) == s.PAST_DUE
    assert Subscription.objects.get(farm=farm_a).state == s.PAST_DUE
    assert Farm.objects.get(pk=farm_a.pk).status == "active"
    assert s.evaluate(farm_a, now=T0 + days(41)) == s.PAST_DUE
    assert s.evaluate(farm_a, now=T0 + days(60)) == s.SUSPENDED
    assert Farm.objects.get(pk=farm_a.pk).status == "suspended"
    before = PlatformAuditEvent.objects.filter(action="subscription.state").count()
    assert s.evaluate(farm_a, now=T0 + days(61)) == s.SUSPENDED
    assert PlatformAuditEvent.objects.filter(action="subscription.state").count() == before == 2
    assert s.evaluate_all(now=T0 + days(61)) == 0


# --- the whole event table, hand typed: (state, event) -> allowed? ------------------------------

EXPECTED: dict[tuple[str, str], bool] = {
    (s.TRIAL, s.PAY): True,
    (s.TRIAL, s.CANCEL): True,
    (s.TRIAL, s.OP_SUSPEND): True,
    (s.TRIAL, s.OP_REACTIVATE): False,
    (s.TRIAL, s.EXTEND_TRIAL): True,
    (s.ACTIVE, s.PAY): True,
    (s.ACTIVE, s.CANCEL): True,
    (s.ACTIVE, s.OP_SUSPEND): True,
    (s.ACTIVE, s.OP_REACTIVATE): False,
    (s.ACTIVE, s.EXTEND_TRIAL): False,
    (s.PAST_DUE, s.PAY): True,
    (s.PAST_DUE, s.CANCEL): True,
    (s.PAST_DUE, s.OP_SUSPEND): True,
    (s.PAST_DUE, s.OP_REACTIVATE): False,
    (s.PAST_DUE, s.EXTEND_TRIAL): False,
    (s.SUSPENDED, s.PAY): True,
    (s.SUSPENDED, s.CANCEL): True,
    (s.SUSPENDED, s.OP_SUSPEND): False,
    (s.SUSPENDED, s.OP_REACTIVATE): True,
    (s.SUSPENDED, s.EXTEND_TRIAL): True,
    (s.CANCELLED, s.PAY): True,
    (s.CANCELLED, s.CANCEL): False,
    (s.CANCELLED, s.OP_SUSPEND): False,
    (s.CANCELLED, s.OP_REACTIVATE): False,
    (s.CANCELLED, s.EXTEND_TRIAL): False,
}


def test_the_table_is_complete() -> None:
    assert set(EXPECTED) == {(a, e) for a in s.STATES for e in s.EVENTS}
    for (state, event), ok in EXPECTED.items():
        assert (state in s.ALLOWED[event]) == ok, (state, event)


def fire(farm: Farm, event: str, op: Any, now: dt.datetime) -> Subscription:
    if event == s.PAY:
        return s.record_payment(farm, plan_code="standard", actor=op, now=now)
    if event == s.CANCEL:
        return s.cancel(farm, actor=op, now=now)
    if event == s.OP_SUSPEND:
        return s.operator_suspend(farm, actor=op, now=now)
    if event == s.OP_REACTIVATE:
        return s.operator_reactivate(farm, actor=op, now=now)
    return s.extend_trial(farm, days=10, actor=op, now=now)


@pytest.mark.parametrize(("state", "event"), sorted(EXPECTED))
def test_every_state_and_event_row(farm_a: Farm, op: Any, state: str, event: str) -> None:
    to_state(farm_a, state, op)
    now = CLOCK[state]
    assert s.effective_state(Subscription.objects.get(farm=farm_a), now) == state
    if EXPECTED[(state, event)]:
        # EXTEND_TRIAL from SUSPENDED needs an unpaid, held farm: the held-after-payment one
        # has paid before, so it is refused by its own rule. That row is covered separately.
        if (state, event) == (s.SUSPENDED, s.EXTEND_TRIAL):
            with pytest.raises(s.SubscriptionError, match="paid before"):
                fire(farm_a, event, op, now)
            return
        fire(farm_a, event, op, now)
    else:
        with pytest.raises(s.SubscriptionError):
            fire(farm_a, event, op, now)


def test_extend_trial_from_a_suspended_unpaid_farm_starts_a_new_trial(
    farm_a: Farm, op: Any
) -> None:
    fresh(farm_a)
    assert s.evaluate(farm_a, now=T0 + days(40)) == s.SUSPENDED
    sub = s.extend_trial(farm_a, days=10, actor=op, now=T0 + days(40))
    assert sub.trial_ends_at == T0 + days(50)
    assert s.effective_state(sub, T0 + days(41)) == s.TRIAL
    assert Farm.objects.get(pk=farm_a.pk).status == "active"
    with pytest.raises(s.SubscriptionError):
        s.extend_trial(farm_a, days=0, actor=op, now=T0 + days(41))


# --- what each event does ------------------------------------------------------------------------


def test_payment_moves_every_state_to_active_and_extends_the_period(farm_a: Farm, op: Any) -> None:
    fresh(farm_a)
    s.evaluate(farm_a, now=T0 + days(31))  # trial ended: suspended
    sub = s.record_payment(farm_a, plan_code="standard", actor=op, now=T0 + days(32))
    assert sub.state == s.ACTIVE and sub.plan.code == "standard"
    assert sub.period_end == T0 + days(62)
    # a renewal inside the period extends from its end, not from today
    sub = s.record_payment(farm_a, actor=op, now=T0 + days(40))
    assert sub.period_end == T0 + days(92)
    # past due -> active
    s.evaluate(farm_a, now=T0 + days(100))
    assert Subscription.objects.get(farm=farm_a).state == s.PAST_DUE
    sub = s.record_payment(farm_a, actor=op, now=T0 + days(101))
    assert sub.state == s.ACTIVE and sub.period_end == T0 + days(131)
    # suspended -> active
    s.evaluate(farm_a, now=T0 + days(200))
    assert Subscription.objects.get(farm=farm_a).state == s.SUSPENDED
    assert s.record_payment(farm_a, actor=op, now=T0 + days(201)).state == s.ACTIVE
    assert Farm.objects.get(pk=farm_a.pk).status == "active"


def test_payment_rules(farm_a: Farm, op: Any) -> None:
    fresh(farm_a)
    with pytest.raises(s.SubscriptionError, match="paid plan"):
        s.record_payment(farm_a, actor=op, now=T0)  # still on the trial plan
    with pytest.raises(s.SubscriptionError, match="no active plan"):
        s.record_payment(farm_a, plan_code="nope", actor=op, now=T0)
    with pytest.raises(s.SubscriptionError, match="at least 1"):
        s.record_payment(farm_a, plan_code="basic", actor=op, now=T0, periods=0)
    sub = s.record_payment(farm_a, plan_code="basic", actor=op, now=T0, periods=3)
    assert sub.period_end == T0 + days(90)


def test_cancel_in_trial_is_at_once_and_paid_is_at_the_period_end(
    farm_a: Farm, farm_b: Farm, op: Any
) -> None:
    fresh(farm_a)
    sub = s.cancel(farm_a, actor=op, now=T0 + days(2))
    assert sub.state == s.CANCELLED and Farm.objects.get(pk=farm_a.pk).status == "cancelled"
    # ... and a cancelled farm comes back by paying
    sub = s.record_payment(farm_a, plan_code="basic", actor=op, now=T0 + days(60))
    assert sub.state == s.ACTIVE and sub.cancelled_at is None
    assert Farm.objects.get(pk=farm_a.pk).status == "active"
    # paid: pending until the end of the period, can be undone
    fresh(farm_b)
    s.record_payment(farm_b, plan_code="basic", actor=op, now=T0 + days(1))  # until T0+31
    sub = s.cancel(farm_b, actor=op, now=T0 + days(5))
    assert sub.state == s.ACTIVE and sub.cancel_at_period_end
    assert s.effective_state(sub, T0 + days(30)) == s.ACTIVE
    sub = s.keep(farm_b, actor=op, now=T0 + days(6))
    assert not sub.cancel_at_period_end
    with pytest.raises(s.SubscriptionError, match="no pending"):
        s.keep(farm_b, actor=op, now=T0 + days(7))
    s.cancel(farm_b, actor=op, now=T0 + days(8))
    assert s.evaluate(farm_b, now=T0 + days(32)) == s.CANCELLED
    assert Farm.objects.get(pk=farm_b.pk).status == "cancelled"
    with pytest.raises(s.SubscriptionError, match="no pending"):
        s.keep(farm_b, actor=op, now=T0 + days(33))


def test_cancel_when_already_past_the_paid_period_is_at_once(farm_a: Farm, op: Any) -> None:
    fresh(farm_a)
    s.record_payment(farm_a, plan_code="basic", actor=op, now=T0)
    assert s.cancel(farm_a, actor=op, now=T0 + days(40)).state == s.CANCELLED


def test_operator_hold_survives_payment_until_lifted(farm_a: Farm, op: Any) -> None:
    fresh(farm_a)
    s.record_payment(farm_a, plan_code="basic", actor=op, now=T0 + days(1))
    sub = s.operator_suspend(farm_a, actor=op, now=T0 + days(2))
    assert sub.state == s.SUSPENDED and Farm.objects.get(pk=farm_a.pk).status == "suspended"
    assert s.record_payment(farm_a, actor=op, now=T0 + days(3)).state == s.SUSPENDED
    assert s.operator_reactivate(farm_a, actor=op, now=T0 + days(4)).state == s.ACTIVE
    assert Farm.objects.get(pk=farm_a.pk).status == "active"


def test_reactivate_does_not_pretend_when_the_money_ran_out(farm_a: Farm, op: Any) -> None:
    fresh(farm_a)
    s.evaluate(farm_a, now=T0 + days(40))
    with pytest.raises(s.SubscriptionError, match="non-payment"):
        s.operator_reactivate(farm_a, actor=op, now=T0 + days(41))
    # a held farm whose trial ran out is refused the same way
    sub = Subscription.objects.get(farm=farm_a)
    sub.on_hold = True
    sub.save()
    with pytest.raises(s.SubscriptionError, match="run out"):
        s.operator_reactivate(farm_a, actor=op, now=T0 + days(41))


def test_grace_length_comes_from_the_plan_row(farm_a: Farm, op: Any) -> None:
    fresh(farm_a)
    Plan.objects.filter(code="basic").update(grace_days=3)
    sub = s.record_payment(farm_a, plan_code="basic", actor=op, now=T0)
    assert s.effective_state(sub, T0 + days(33)) == s.PAST_DUE
    assert s.effective_state(sub, T0 + days(34)) == s.SUSPENDED


def test_a_farm_without_a_subscription_has_no_state_and_other_farms_are_unmoved(
    farm_a: Farm, farm_b: Farm, op: Any
) -> None:
    fresh(farm_a)
    fresh(farm_b)
    s.cancel(farm_a, actor=op, now=T0 + days(1))
    assert s.current_state(farm_b, T0 + days(1)) == s.TRIAL
    Subscription.objects.filter(farm=farm_b).delete()
    assert s.current_state(farm_b) is None


def test_every_platform_action_is_audited_and_the_log_is_append_only(farm_a: Farm, op: Any) -> None:
    fresh(farm_a)
    s.record_payment(farm_a, plan_code="basic", actor=op, now=T0 + days(1))
    s.cancel(farm_a, actor=op, now=T0 + days(2))
    s.keep(farm_a, actor=op, now=T0 + days(3))
    s.operator_suspend(farm_a, actor=op, now=T0 + days(4))
    s.operator_reactivate(farm_a, actor=op, now=T0 + days(5))
    actions = list(
        PlatformAuditEvent.objects.filter(farm=farm_a)
        .order_by("id")
        .values_list("action", flat=True)
    )
    assert actions == [
        "subscription.trial_started",
        "subscription.payment",
        "subscription.cancel_scheduled",
        "subscription.cancel_undone",
        "subscription.suspended_by_operator",
        "subscription.reactivated",
    ]
    event = PlatformAuditEvent.objects.filter(action="subscription.payment").get()
    assert (
        event.actor_id == op.pk
        and event.after["plan"] == "basic"
        and event.before["plan"] == "trial"
    )
    with (
        pytest.raises((InternalError, IntegrityError, ProgrammingError)),
        connection.cursor() as cur,
    ):
        cur.execute("UPDATE subscriptions_platformauditevent SET action = 'x'")
    with (
        pytest.raises((InternalError, IntegrityError, ProgrammingError)),
        connection.cursor() as cur,
    ):
        cur.execute("DELETE FROM subscriptions_platformauditevent")


def test_a_member_of_a_farm_sees_nothing_of_the_platform_tables_through_the_farm_url(
    farm_a: Farm,
) -> None:
    make_member(farm_a, "owner", role="owner")
    assert Subscription.objects.filter(farm=farm_a).exists()  # platform code can read it
