"""M8d: billing records (FR-B5, B6) and the operator's pages. Platform side only."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

import pytest
from django.db import connection
from django.db.utils import IntegrityError, InternalError, ProgrammingError
from django.test import Client
from django.utils import timezone

from apps.accounts.models import Person
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.ledger.models import JournalEntry
from apps.subscriptions import billing as b
from apps.subscriptions import services as s
from apps.subscriptions.models import (
    PlatformAuditEvent,
    Subscription,
    SubscriptionInvoice,
    SubscriptionPayment,
)
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]

T0 = dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.UTC)
D = dt.date(2026, 1, 10)


def days(n: float) -> dt.timedelta:
    return dt.timedelta(days=n)


@pytest.fixture
def op() -> Person:
    return Person.objects.create_operator("ops1", "correct-horse-1", display_name="Ops")


def trial_over(farm: Farm) -> None:
    """T0 is the first trial day."""
    Subscription.objects.filter(farm=farm).update(trial_ends_at=T0 + days(30), state_changed_at=T0)


def invoice(farm: Farm, op: Person, amount: str = "100.00", plan: str = "basic", **kw: Any):
    return b.create_invoice(farm, actor=op, plan_code=plan, amount=amount, **kw)


def pay(inv: Any, op: Person, amount: str, now: dt.datetime | None = None) -> SubscriptionPayment:
    now = now or T0 + days(31)
    return b.record_payment(inv, actor=op, amount=amount, paid_on=D, now=now)


def test_invoices_are_numbered_apart_from_sales_and_never_edited(
    farm_a: Farm, farm_b: Farm, op: Person
) -> None:
    one, two = invoice(farm_a, op), invoice(farm_b, op, amount="250.50", plan="standard", periods=2)
    assert (one.number, two.number) == ("SINV-000001", "SINV-000002")
    assert two.amount == Decimal("250.50") and two.periods == 2
    assert PlatformAuditEvent.objects.filter(action="billing.invoice_created").count() == 2
    with (
        pytest.raises((InternalError, IntegrityError, ProgrammingError)),
        connection.cursor() as cur,
    ):
        cur.execute("UPDATE subscriptions_subscriptioninvoice SET amount = 1")
    with (
        pytest.raises((InternalError, IntegrityError, ProgrammingError)),
        connection.cursor() as cur,
    ):
        cur.execute("DELETE FROM subscriptions_subscriptioninvoice")
    with (
        pytest.raises((InternalError, IntegrityError, ProgrammingError)),
        connection.cursor() as cur,
    ):
        cur.execute("DELETE FROM subscriptions_subscriptionpayment")


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"plan": "trial"}, "paid plan"),
        ({"plan": "nope"}, "no active plan"),
        ({"amount": "0"}, "more than zero"),
        ({"amount": "-5"}, "more than zero"),
        ({"amount": "abc"}, "must be a number"),
        ({"periods": 0}, "1 to 24"),
        ({"periods": 25}, "1 to 24"),
        ({"periods": "x"}, "whole number"),
    ],
)
def test_invoice_rules(farm_a: Farm, op: Person, kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(b.BillingError, match=message):
        invoice(farm_a, op, **kwargs)


def test_amounts_round_half_up_once(farm_a: Farm, op: Person) -> None:
    assert invoice(farm_a, op, amount="10.005").amount == Decimal("10.01")


def test_a_full_payment_moves_a_suspended_farm_to_active_and_extends_the_period(
    farm_a: Farm, op: Person
) -> None:
    trial_over(farm_a)
    s.evaluate(farm_a, now=T0 + days(40))
    assert Subscription.objects.get(farm=farm_a).state == s.SUSPENDED
    inv = invoice(farm_a, op, periods=2)
    now = T0 + days(41)
    first = pay(inv, op, "40.00", now)
    # a part payment changes nothing
    assert s.effective_state(Subscription.objects.get(farm=farm_a), now) == s.SUSPENDED
    assert b.outstanding(inv) == Decimal("60.00") and b.paid(inv) == Decimal("40.00")
    pay(inv, op, "60.00", now)
    sub = Subscription.objects.get(farm=farm_a)
    assert sub.state == s.ACTIVE and sub.plan.code == "basic"
    assert sub.period_end == now + days(60)  # two periods of 30 days
    assert Farm.objects.get(pk=farm_a.pk).status == "active"
    assert b.outstanding(inv) == Decimal("0.00") and first.pk
    assert PlatformAuditEvent.objects.filter(action="billing.invoice_applied").count() == 1


def test_a_payment_moves_past_due_to_active(farm_a: Farm, op: Person) -> None:
    trial_over(farm_a)
    s.record_payment(farm_a, plan_code="basic", now=T0 + days(1))  # until T0+31
    s.evaluate(farm_a, now=T0 + days(35))
    assert Subscription.objects.get(farm=farm_a).state == s.PAST_DUE
    pay(invoice(farm_a, op), op, "100.00", T0 + days(36))
    assert Subscription.objects.get(farm=farm_a).state == s.ACTIVE


def test_overpaying_and_wrong_methods_are_refused(farm_a: Farm, op: Person) -> None:
    inv = invoice(farm_a, op)
    with pytest.raises(b.BillingError, match="still open"):
        pay(inv, op, "100.01")
    with pytest.raises(b.BillingError, match="method"):
        b.record_payment(inv, actor=op, amount="1", paid_on=D, method="gold")
    with pytest.raises(b.BillingError, match="more than zero"):
        pay(inv, op, "0")
    assert not SubscriptionPayment.objects.exists()


def test_a_credit_note_fixes_a_wrong_invoice_and_cannot_overcredit(
    farm_a: Farm, op: Person
) -> None:
    trial_over(farm_a)
    inv = invoice(farm_a, op)
    pay(inv, op, "30.00")
    note = b.create_credit_note(inv, actor=op, amount="20.00", memo="wrong plan")
    assert note.number == "SCN-000002" and note.credit_for == inv
    assert b.outstanding(inv) == Decimal("50.00")
    with pytest.raises(b.BillingError, match="cannot be credited more"):
        b.create_credit_note(inv, actor=op, amount="50.01")
    with pytest.raises(b.BillingError, match="against an invoice"):
        b.create_credit_note(note, actor=op, amount="1")
    with pytest.raises(b.BillingError, match="no balance"):
        b.outstanding(note)
    with pytest.raises(b.BillingError, match="against an invoice"):
        pay(note, op, "1")
    # crediting what is left settles the invoice without any payment: the farm is not extended
    b.create_credit_note(inv, actor=op, amount="50.00")
    assert b.outstanding(inv) == Decimal("0.00")
    assert not PlatformAuditEvent.objects.filter(action="billing.invoice_applied").exists()


def test_a_reversal_undoes_a_payment_once_and_never_extends_twice(farm_a: Farm, op: Person) -> None:
    trial_over(farm_a)
    inv = invoice(farm_a, op)
    p1 = pay(inv, op, "100.00")
    end = Subscription.objects.get(farm=farm_a).period_end
    back = b.reverse_payment(p1, actor=op, memo="bounced")
    assert back.kind == "reversal" and back.reverses == p1
    assert b.paid(inv) == Decimal("0.00") and b.outstanding(inv) == Decimal("100.00")
    with pytest.raises(b.BillingError, match="already reversed"):
        b.reverse_payment(p1, actor=op)
    with pytest.raises(b.BillingError, match="Only a payment"):
        b.reverse_payment(back, actor=op)
    # the period given in good faith stays; paying the same invoice again does not extend it twice
    assert Subscription.objects.get(farm=farm_a).period_end == end
    pay(inv, op, "100.00")
    assert Subscription.objects.get(farm=farm_a).period_end == end
    assert PlatformAuditEvent.objects.filter(action="billing.invoice_applied").count() == 1


def test_what_was_paid_is_added_up_from_rows_per_farm(
    farm_a: Farm, farm_b: Farm, op: Person
) -> None:
    a, bb = invoice(farm_a, op), invoice(farm_b, op)
    pay(a, op, "10.00")
    pay(bb, op, "25.00")
    assert b.paid(a) == Decimal("10.00") and b.paid(bb) == Decimal("25.00")
    assert {p.farm_id for p in SubscriptionPayment.objects.filter(invoice=a)} == {farm_a.pk}


def test_overdue_reminder_list(farm_a: Farm, farm_b: Farm, op: Person) -> None:
    late = invoice(farm_a, op, due_date=dt.date(2026, 1, 5))
    paid_up = invoice(farm_b, op, due_date=dt.date(2026, 1, 5))
    invoice(farm_b, op, due_date=dt.date(2026, 3, 1))  # not due yet
    pay(paid_up, op, "100.00")
    assert [i.pk for i in b.overdue_invoices(today=dt.date(2026, 1, 20))] == [late.pk]


def test_billing_never_touches_a_farms_ledger(farm_a: Farm, op: Person) -> None:
    make_member(farm_a, "owner", role="owner")
    with farm_context(farm_a):
        before = JournalEntry.objects.count()
    trial_over(farm_a)
    inv = invoice(farm_a, op)
    pay(inv, op, "100.00")
    b.create_credit_note(invoice(farm_a, op), actor=op, amount="5.00")
    with farm_context(farm_a):
        assert JournalEntry.objects.count() == before == 0


def test_every_billing_action_is_in_the_platform_audit_log(farm_a: Farm, op: Person) -> None:
    trial_over(farm_a)
    inv = invoice(farm_a, op)
    p = pay(inv, op, "100.00")
    b.reverse_payment(p, actor=op)
    b.create_credit_note(invoice(farm_a, op), actor=op, amount="1.00")
    actions = list(
        PlatformAuditEvent.objects.filter(action__startswith="billing.")
        .order_by("id")
        .values_list("action", flat=True)
    )
    assert actions == [
        "billing.invoice_created",
        "billing.payment_recorded",
        "billing.invoice_applied",
        "billing.payment_reversed",
        "billing.invoice_created",
        "billing.credit_note_created",
    ]
    assert (
        PlatformAuditEvent.objects.filter(action="billing.payment_recorded").get().actor_id == op.pk
    )


# --- the operator's pages -----------------------------------------------------------------------

PLATFORM = "platform.localhost"


def ops_client(op: Person) -> Client:
    c = Client()
    c.force_login(op, backend="apps.accounts.backends.MembershipBackend")
    return c


def test_the_pages_open_for_the_operator_and_not_on_a_farm_address(
    farm_a: Farm, op: Person
) -> None:
    c = ops_client(op)
    for name in (
        "plan",
        "subscription",
        "farmusage",
        "subscriptioninvoice",
        "subscriptionpayment",
        "platformauditevent",
    ):
        r = c.get(f"/admin/subscriptions/{name}/", HTTP_HOST=PLATFORM)
        assert r.status_code == 200, name
    assert c.get("/admin/subscriptions/plan/", HTTP_HOST="farm-a.localhost").status_code == 404


def test_adding_an_invoice_and_a_payment_in_the_pages_goes_through_the_services(
    farm_a: Farm, op: Person
) -> None:
    trial_over(farm_a)
    c = ops_client(op)
    plan = s.Plan.objects.get(code="basic")
    r = c.post(
        "/admin/subscriptions/subscriptioninvoice/add/",
        {"farm": farm_a.pk, "plan": plan.pk, "periods": 1, "amount": "75.00", "memo": "Jan"},
        HTTP_HOST=PLATFORM,
    )
    assert r.status_code == 302, r.content[:300]
    inv = SubscriptionInvoice.objects.get()
    assert inv.number == "SINV-000001" and inv.created_by_id == op.pk
    r = c.post(
        "/admin/subscriptions/subscriptionpayment/add/",
        {
            "invoice": inv.pk,
            "amount": "75.00",
            "paid_on": "2026-01-10",
            "method": "bank_transfer",
            "reference": "TX1",
        },
        HTTP_HOST=PLATFORM,
    )
    assert r.status_code == 302, r.content[:300]
    assert Subscription.objects.get(farm=farm_a).state == s.ACTIVE
    assert PlatformAuditEvent.objects.filter(action="billing.payment_recorded").count() == 1
    # an invoice row cannot be edited from the pages
    assert c.post(
        f"/admin/subscriptions/subscriptioninvoice/{inv.pk}/change/",
        {"memo": "x"},
        HTTP_HOST=PLATFORM,
    ).status_code in (302, 403)
    assert SubscriptionInvoice.objects.get().memo == "Jan"


def test_subscription_actions_in_the_pages_use_the_state_machine(farm_a: Farm, op: Person) -> None:
    c = ops_client(op)
    url = "/admin/subscriptions/subscription/"
    pk = Subscription.objects.get(farm=farm_a).pk
    assert (
        c.post(url, {"action": "suspend", "_selected_action": [pk]}, HTTP_HOST=PLATFORM).status_code
        == 302
    )
    sub = Subscription.objects.get(farm=farm_a)
    assert sub.on_hold and Farm.objects.get(pk=farm_a.pk).status == "suspended"
    c.post(url, {"action": "reactivate", "_selected_action": [pk]}, HTTP_HOST=PLATFORM)
    assert not Subscription.objects.get(farm=farm_a).on_hold
    before = Subscription.objects.get(farm=farm_a).trial_ends_at
    assert before is not None
    c.post(url, {"action": "extend_14", "_selected_action": [pk]}, HTTP_HOST=PLATFORM)
    assert Subscription.objects.get(farm=farm_a).trial_ends_at == before + days(14)
    c.post(url, {"action": "cancel_now", "_selected_action": [pk]}, HTTP_HOST=PLATFORM)
    assert Subscription.objects.get(farm=farm_a).state == s.CANCELLED
    assert PlatformAuditEvent.objects.filter(actor=op).count() >= 4
    # the subscription row itself cannot be edited by hand
    assert c.get(f"{url}{pk}/change/", HTTP_HOST=PLATFORM).status_code == 200
    assert c.post(f"{url}{pk}/change/", {"state": "active"}, HTTP_HOST=PLATFORM).status_code in (
        302,
        403,
    )
    assert Subscription.objects.get(farm=farm_a).state == s.CANCELLED


def test_a_farm_member_cannot_reach_the_pages(farm_a: Farm) -> None:
    person = make_member(farm_a, "owner", role="owner")
    c = Client()
    c.force_login(person, backend="apps.accounts.backends.MembershipBackend")
    r = c.get("/admin/subscriptions/subscription/", HTTP_HOST=PLATFORM)
    assert r.status_code in (302, 403)
    assert timezone.now()
