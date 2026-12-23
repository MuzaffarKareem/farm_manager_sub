"""Simultaneous requests on one farm (PLAN 8.6 items 3, 4): the row locks decide, never luck."""

from __future__ import annotations

import datetime
import threading
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from django.db import connection

from apps.approvals import services as approvals
from apps.approvals.services import Overdraft
from apps.cash import services as cash_services
from apps.cash.models import FinancialAccount
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.ledger import selectors
from apps.masters import services as masters
from apps.masters.models import Item
from apps.payments import services as payments
from apps.payments.services import PaymentError
from apps.purchases import services as buying
from apps.returns import services as returns
from apps.returns.models import SalesReturn
from apps.returns.services import ReturnError
from apps.sales import services as sales
from tests.purchases.conftest import *  # noqa: F403 - fixtures farm, owner, admin

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
D = Decimal
DAY = datetime.date(2026, 11, 5)


def race(farm: Farm, jobs: list[Callable[[], str]]) -> list[str]:
    """Run every job at the same moment in its own connection; return what each reported."""
    out: list[str] = []
    barrier = threading.Barrier(len(jobs))

    def run(job: Callable[[], str]) -> None:
        try:
            with farm_context(Farm.objects.get(pk=farm.pk)):
                barrier.wait(timeout=30)
                out.append(job())
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(j,)) for j in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=90)
    return out


def cash() -> FinancialAccount:
    return FinancialAccount.objects.get(kind="farm_cash")


def test_two_simultaneous_refunds_cannot_both_take_the_same_credit(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        c = masters.create_customer(actor=admin, name="Ali")
        approvals.approve(
            cash_services.create_opening_balance(
                actor=owner, financial_account_id=cash().pk, amount="1000.00", doc_date=DAY
            ),
            actor=owner,
        )
        approvals.approve(
            payments.create_payment(
                actor=owner,
                customer_id=c.pk,
                financial_account_id=cash().pk,
                amount="500.00",
                doc_date=DAY,
            ),
            actor=owner,
        )
        cid, acct = c.pk, cash().pk

    def job() -> str:
        try:
            payments.create_refund(
                actor=owner,
                customer_id=cid,
                financial_account_id=acct,
                amount="300.00",
                doc_date=DAY,
            )
            return "made"
        except PaymentError:
            return "refused"

    assert sorted(race(farm, [job, job])) == ["made", "refused"]


def test_two_simultaneous_returns_cannot_both_use_the_same_eggs(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        c = masters.create_customer(actor=admin, name="Ali")
        item = Item.objects.get(name="L1")
        inv = approvals.approve(
            sales.create_invoice(
                actor=owner,
                customer_id=c.pk,
                doc_date=DAY,
                lines=[{"item_id": item.pk, "rate": "100.00", "parts": {"box": 1}}],
            ),
            actor=owner,
        )
        iid, item_id = inv.pk, item.pk

    def job() -> str:
        try:
            returns.create_return(
                actor=owner,
                invoice_id=iid,
                doc_date=DAY,
                lines=[{"item_id": item_id, "rate": "100.00", "parts": {"egg": 200}}],
            )
            return "made"
        except ReturnError:
            return "refused"

    assert sorted(race(farm, [job, job])) == ["made", "refused"]
    with farm_context(farm):
        assert SalesReturn.objects.count() == 1


def test_two_simultaneous_vendor_payments_cannot_both_spend_the_same_cash(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v = buying.create_vendor(actor=admin, name="Mill")
        approvals.approve(
            cash_services.create_opening_balance(
                actor=owner, financial_account_id=cash().pk, amount="100.00", doc_date=DAY
            ),
            actor=owner,
        )
        docs = [
            buying.create_vendor_payment(
                actor=owner,
                vendor_id=v.pk,
                financial_account_id=cash().pk,
                amount="60.00",
                doc_date=DAY,
            )
            for _ in range(2)
        ]
        ids = [d.pk for d in docs]

    def job_for(pk: int) -> Callable[[], str]:
        def job() -> str:
            from apps.purchases.models import VendorPayment

            try:
                approvals.approve(VendorPayment.objects.get(pk=pk), actor=owner)
                return "approved"
            except Overdraft:
                return "refused"

        return job

    result: Any = race(farm, [job_for(i) for i in ids])
    assert sorted(result) == ["approved", "refused"]
    with farm_context(farm):
        assert selectors.financial_account_balance(cash().pk) == D("40.00")
