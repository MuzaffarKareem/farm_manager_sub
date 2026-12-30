"""M11: the billing cycle (renewal bills, choosing a plan, settings). Platform side only."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import Person
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.subscriptions import billing as b
from apps.subscriptions import cycle
from apps.subscriptions import services as s
from apps.subscriptions.models import Plan, Subscription, SubscriptionInvoice
from apps.subscriptions.summary import banner, page, summary
from tests.accounts.helpers import PASSWORD
from tests.conftest import make_farm, make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]

H = "alpha.localhost"
NOW = dt.datetime(2026, 3, 1, 12, 0, tzinfo=dt.UTC)


def days(n: float) -> dt.timedelta:
    return dt.timedelta(days=n)


def priced() -> None:
    s.ensure_default_plans()
    for code, price in (("basic", "10.00"), ("standard", "20.00"), ("business", "50.00")):
        Plan.objects.filter(code=code).update(price=Decimal(price))


@pytest.fixture
def farm() -> Farm:
    priced()
    return make_farm("Alpha Farm", H)


def paid_until(farm: Farm, end: dt.datetime, plan: str = "standard") -> None:
    Subscription.objects.filter(farm=farm).update(
        plan=Plan.objects.get(code=plan),
        state="active",
        period_start=end - days(30),
        period_end=end,
    )


def bills(farm: Farm) -> list[SubscriptionInvoice]:
    return list(SubscriptionInvoice.objects.filter(farm=farm).order_by("seq"))


# --- the daily job ------------------------------------------------------------------------------


def test_the_job_bills_a_renewal_once_inside_the_lead_days(farm: Farm) -> None:
    paid_until(farm, NOW + days(10))
    assert cycle.run_billing(now=NOW) == 0  # 10 days out, lead is 7
    assert cycle.run_billing(now=NOW + days(4)) == 1
    assert cycle.run_billing(now=NOW + days(5)) == 0
    (bill,) = bills(farm)
    assert bill.amount == Decimal("20.00")
    assert bill.due_date == timezone.localtime(NOW + days(10)).date()
    assert bill.period_start == NOW + days(10)


@pytest.mark.parametrize("change", [{"on_hold": True}, {"cancel_at_period_end": True}])
def test_the_job_skips_held_and_cancelling_farms(farm: Farm, change: dict[str, Any]) -> None:
    paid_until(farm, NOW + days(3))
    Subscription.objects.filter(farm=farm).update(**change)
    assert cycle.run_billing(now=NOW) == 0


def test_the_job_skips_trials_unpriced_plans_and_farms_with_an_open_bill(farm: Farm) -> None:
    assert cycle.run_billing(now=NOW) == 0  # a trial
    paid_until(farm, NOW + days(3))
    Plan.objects.filter(code="standard").update(price=None)
    assert cycle.run_billing(now=NOW) == 0
    priced()
    Plan.objects.filter(code="standard").update(price=Decimal("20.00"))
    b.create_invoice(farm, actor=None, plan_code="standard", amount="5")
    assert cycle.run_billing(now=NOW) == 0


def test_paying_the_renewal_moves_the_period_on_and_the_next_one_bills_later(farm: Farm) -> None:
    paid_until(farm, NOW + days(3))
    cycle.run_billing(now=NOW)
    b.record_payment(bills(farm)[0], actor=None, amount="20", paid_on=NOW.date(), now=NOW)
    sub = Subscription.objects.get(farm=farm)
    assert sub.period_end == NOW + days(33)
    assert cycle.run_billing(now=NOW + days(1)) == 0
    assert cycle.run_billing(now=NOW + days(27)) == 1


# --- choosing a plan ----------------------------------------------------------------------------


def choose(farm: Farm, code: str, now: dt.datetime = NOW) -> None:
    with farm_context(farm):
        cycle.choose_plan(farm, code, actor=None, now=now)


def test_a_trial_farm_is_billed_at_once_and_only_once(farm: Farm) -> None:
    choose(farm, "basic", timezone.now())
    choose(farm, "basic", timezone.now())
    (bill,) = bills(farm)
    assert bill.plan is not None and bill.plan.code == "basic"
    assert bill.amount == Decimal("10.00")


def test_a_paid_farm_gets_the_new_plan_on_its_next_bill(farm: Farm) -> None:
    paid_until(farm, NOW + days(20))
    choose(farm, "basic")
    assert bills(farm) == []
    assert cycle.run_billing(now=NOW + days(14)) == 1
    assert bills(farm)[0].amount == Decimal("10.00")
    b.record_payment(
        bills(farm)[0], actor=None, amount="10", paid_on=NOW.date(), now=NOW + days(14)
    )
    sub = Subscription.objects.select_related("plan").get(farm=farm)
    assert sub.plan.code == "basic" and sub.next_plan_id is None


def test_changing_after_the_bill_was_issued_credits_it_and_bills_again(farm: Farm) -> None:
    paid_until(farm, NOW + days(3))
    cycle.run_billing(now=NOW)
    choose(farm, "business")
    old, note, new = bills(farm)
    assert b.outstanding(old) == 0 and note.kind == "credit_note"
    assert new.amount == Decimal("50.00") and new.period_start == old.period_start


def test_a_change_is_refused_when_money_is_already_on_the_bill(farm: Farm) -> None:
    paid_until(farm, NOW + days(3))
    cycle.run_billing(now=NOW)
    b.record_payment(bills(farm)[0], actor=None, amount="5", paid_on=NOW.date(), now=NOW)
    with pytest.raises(s.SubscriptionError, match="already"):
        choose(farm, "business")


def test_a_plan_too_small_for_the_people_is_refused(farm: Farm) -> None:
    for n, role in enumerate(("owner", "admin", "admin", "admin")):
        make_member(farm, f"p{n}", role=role)
    with pytest.raises(s.SubscriptionError, match="people"):
        choose(farm, "basic")


@pytest.mark.parametrize("code", ["trial", "nothing"])
def test_only_priced_paid_plans_can_be_chosen(farm: Farm, code: str) -> None:
    with pytest.raises(s.SubscriptionError):
        choose(farm, code)
    Plan.objects.filter(code="basic").update(price=None)
    with pytest.raises(s.SubscriptionError):
        choose(farm, "basic")


# --- what the Owner sees ------------------------------------------------------------------------


def test_the_banner_names_an_open_bill_to_the_owner_only(farm: Farm) -> None:
    paid_until(farm, NOW + days(3))
    cycle.run_billing(now=NOW)
    info = summary(farm.pk, now=NOW)
    assert "SINV-000001" in (banner(info, "owner") or "")
    assert banner(info, "admin") is None


def test_the_page_carries_plans_and_how_to_pay(farm: Farm) -> None:
    row = cycle.platform_settings()
    row.pay_instructions, row.currency = "Bank X, account in your contract", "Rs"
    row.save()
    make_member(farm, "boss", role="owner")
    with farm_context(farm):
        data = page(farm.pk)
    assert data["pay_instructions"].startswith("Bank X") and data["currency"] == "Rs"
    assert {p["code"]: p["price"] for p in data["plans"]}["basic"] == "10.00"
    assert "trial" not in {p["code"] for p in data["plans"]}


def test_the_owner_chooses_over_http_and_others_cannot(farm: Farm) -> None:
    make_member(farm, "boss", role="owner")
    make_member(farm, "helper", role="admin")
    for name, expected in (("helper", 403), ("boss", 200)):
        c = Client()
        login = c.post(
            "/api/auth/login/",
            json.dumps({"username": name, "password": PASSWORD}),
            content_type="application/json",
            HTTP_HOST=H,
        )
        assert login.status_code == 200
        r = c.post(
            "/api/subscription/plan/",
            json.dumps({"plan": "basic"}),
            content_type="application/json",
            HTTP_HOST=H,
        )
        assert r.status_code == expected, r.content
    assert len(bills(farm)) == 1


def test_the_operator_sets_prices_and_settings(farm: Farm) -> None:
    Person.objects.create_operator("ops1", "correct-horse-1", display_name="Ops")
    c = Client()
    host = "platform.localhost"

    def send(method: str, url: str, data: Any) -> Any:
        return getattr(c, method)(
            url, json.dumps(data), content_type="application/json", HTTP_HOST=host
        )

    send("post", "/api/platform/login/", {"login_name": "ops1", "password": "correct-horse-1"})
    plan = Plan.objects.get(code="basic")
    assert (
        send("put", f"/api/platform/plans/{plan.pk}/", {"price": "12.5"}).json()["price"] == "12.50"
    )
    assert send("put", f"/api/platform/plans/{plan.pk}/", {"price": ""}).json()["price"] is None
    assert send("put", f"/api/platform/plans/{plan.pk}/", {"price": "-1"}).status_code == 400
    r = send("put", "/api/platform/settings/", {"invoice_lead_days": 10, "currency": "Rs"})
    assert r.status_code == 200 and r.json()["invoice_lead_days"] == 10
    assert send("put", "/api/platform/settings/", {"invoice_lead_days": 99}).status_code == 400
    assert c.get("/api/platform/settings/", HTTP_HOST=host).json()["currency"] == "Rs"
