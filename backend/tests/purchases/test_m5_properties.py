"""Random mixes of vendor, return and refund documents with the older money documents on TWO
farms (PLAN 8.6 items 2, 3, 4, 6): after every step the books and the M5 invariants must hold.

Invariants: entries balance; Farm Cash and banks never negative; a vendor's balance equals what
FIFO says is still due less the advance; a customer's balance equals the same for receivables
(returns and refunds included); approved returns never exceed what an invoice sold or its net
total; 2100 lines name a vendor and nothing else does; refusals match the prediction exactly.
"""

from __future__ import annotations

import itertools
from collections import defaultdict
from decimal import Decimal
from typing import Any

import pytest
from django.db.models import Sum
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.approvals import services as approvals
from apps.approvals.models import FinancialDocument, Status
from apps.approvals.services import ApprovalError, Overdraft
from apps.cash import services as cash_services
from apps.cash.models import FinancialAccount
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.ledger import selectors
from apps.ledger.models import JournalLine
from apps.masters.models import Item
from apps.payments import selectors as receivables
from apps.payments import services as payments
from apps.payments.models import CustomerRefund
from apps.payments.services import PaymentError
from apps.purchases import selectors as payables
from apps.purchases import services as buying
from apps.purchases.models import PurchaseItem, Vendor
from apps.returns import services as returns
from apps.returns.models import SalesReturn
from apps.returns.services import ReturnError
from apps.sales import services as sales
from apps.sales.models import Invoice
from apps.sales.pricing import egg_amount
from tests.cash.test_money_properties import amount, day, world

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
D = Decimal
ZERO = D("0.00")
COUNTER = itertools.count(1)


def world5(farm: Farm) -> dict[str, Any]:
    w = world(farm)
    with farm_context(farm):
        vendor = Vendor.objects.filter(name="V").first() or buying.create_vendor(
            actor=w["owner"], name="V"
        )
        pitem = PurchaseItem.objects.filter(name="Mash").first() or buying.create_item(
            actor=w["owner"], name="Mash", unit_label="Bag", head_id=w["head"].pk
        )
        w = {**w, "vendor": vendor, "pitem": pitem, "l1": Item.objects.get(name="L1")}
    return w


def check_m5(farm: Farm, w: dict[str, Any]) -> None:
    with farm_context(farm):
        lines = JournalLine.objects.aggregate(d=Sum("debit"), c=Sum("credit"))
        assert (lines["d"] or ZERO) == (lines["c"] or ZERO)
        for account in FinancialAccount.objects.all():
            if account.holds_cash:
                assert selectors.financial_account_balance(account.pk) >= 0
        assert not JournalLine.objects.filter(vendor__isnull=True, account__code="2100").exists()
        assert (
            not JournalLine.objects.filter(vendor__isnull=False)
            .exclude(account__code="2100")
            .exists()
        )
        v = w["vendor"]
        al = payables.vendor_allocation(v.pk)
        assert payables.vendor_balance(v.pk) == sum((s.due for s in al.debits), ZERO) - al.credit
        assert al.credit >= 0 and all(s.due >= 0 for s in al.debits)
        c = w["customer"]
        ca = receivables.customer_allocation(c.pk)
        assert selectors.customer_balance(c.pk) == sum((s.due for s in ca.debits), ZERO) - ca.credit
        assert ca.credit >= 0 and all(s.due >= 0 for s in ca.debits)
        for inv in Invoice.objects.filter(status=Status.APPROVED):
            sold = returns.sold_units(inv)
            back = returns.returned_units(inv, statuses=(Status.APPROVED,))
            assert all(back[i] <= sold.get(i, 0) for i in back), "returned more than sold"
            assert returns.returned_money(inv, statuses=(Status.APPROVED,)) <= inv.net_total


ops_st = st.lists(
    st.tuples(
        st.integers(0, 1),
        st.sampled_from(
            [
                "inv",
                "inv",
                "ret",
                "ret",
                "ret",
                "rfd",
                "pay",
                "cob",
                "bill",
                "vpay",
                "vcn",
                "vcn_d",
                "vob",
                "rev",
            ]
        ),
        st.integers(1, 60_000),
        st.integers(0, 40),
        st.integers(0, 40),
    ),
    min_size=12,
    max_size=40,
)


def approve_checking(doc: FinancialDocument, docs: list[Any], overdraws: bool) -> None:
    try:
        done = approvals.approve(doc, actor=_OWNER[0])
    except Overdraft:
        assert overdraws, "refused although the money was there"
        doc.refresh_from_db()
        assert doc.status == Status.PENDING and doc.journal_entry_id is None
        return
    assert not overdraws, "approved although it overdrew the account"
    docs.append(done)


_OWNER: list[Any] = [None]


def step(w: dict[str, Any], docs: list[Any], kind: str, a: int, b: int, c: int) -> None:
    owner, accts, cust, vendor = w["owner"], w["accounts"], w["customer"], w["vendor"]
    _OWNER[0] = owner
    src = accts[b % 2 if b % 3 else b % len(accts)]  # mostly cash/bank, sometimes custody
    when = day(b + c)
    money = amount(a)
    doc: Any
    if kind == "inv":
        inv = sales.create_invoice(
            actor=owner,
            customer_id=cust.pk,
            doc_date=when,
            lines=[{"item_id": w["l1"].pk, "rate": "100.00", "parts": {"box": 1 + a % 5}}],
        )
        approve_checking(inv, docs, False)
    elif kind == "pay":
        doc = payments.create_payment(
            actor=owner,
            customer_id=cust.pk,
            financial_account_id=src.pk,
            amount=money,
            doc_date=when,
        )
        approve_checking(doc, docs, False)
    elif kind == "cob":
        doc = cash_services.create_opening_balance(
            actor=owner, financial_account_id=src.pk, amount=money, doc_date=when
        )
        approve_checking(doc, docs, False)
    elif kind == "ret":
        approved = [d for d in docs if isinstance(d, Invoice) and _fresh(d)]
        if not approved:
            return
        inv = approved[a % len(approved)]
        when = max(when, inv.doc_date)
        eggs = 1 + a % 700
        can = returns.returnable(inv)["items"][0]
        rate = "100.00" if c % 2 else "20.00"  # cheap returns hit the egg limit before the money
        asked = egg_amount(D(rate), boxes=0, trays=0, eggs=eggs)
        room = D(returns.returnable(inv)["money_left"])
        should_fail = eggs > can["left"] or asked > room
        try:
            doc = returns.create_return(
                actor=owner,
                invoice_id=inv.pk,
                doc_date=when,
                lines=[{"item_id": w["l1"].pk, "rate": rate, "parts": {"egg": eggs}}],
            )
        except ReturnError:
            assert should_fail, "a return inside the limits was refused"
            return
        assert not should_fail, "a return over the limits was accepted"
        try:
            docs.append(approvals.approve(doc, actor=owner))
        except ApprovalError:  # e.g. its invoice was reversed meanwhile
            doc.refresh_from_db()
            assert doc.status == Status.PENDING
    elif kind == "rfd":
        pending = sum(
            (r.amount for r in CustomerRefund.objects.filter(status=Status.PENDING)), ZERO
        )
        room = receivables.customer_credit(cust.pk) - pending
        try:
            doc = payments.create_refund(
                actor=owner,
                customer_id=cust.pk,
                financial_account_id=src.pk,
                amount=money,
                doc_date=when,
            )
        except PaymentError:
            assert D(money) > room, "a refund inside the credit was refused"
            return
        assert D(money) <= room, "a refund over the credit was accepted"
        approve_checking(
            doc,
            docs,
            src.holds_cash and D(money) > selectors.financial_account_balance(src.pk),
        )
    elif kind == "bill":
        doc = buying.create_bill(
            actor=owner,
            vendor_id=vendor.pk,
            doc_date=when,
            lines=[
                {
                    "item_id": w["pitem"].pk,
                    "quantity": f"{1 + a % 50}.{b % 100:02d}",
                    "rate": "7.30",
                }
            ],
        )
        approve_checking(doc, docs, False)
    elif kind == "vob":
        approve_checking(
            buying.create_opening_balance(
                actor=owner, vendor_id=vendor.pk, amount=money, doc_date=when
            ),
            docs,
            False,
        )
    elif kind == "vpay":
        doc = buying.create_vendor_payment(
            actor=owner,
            vendor_id=vendor.pk,
            financial_account_id=src.pk,
            amount=money,
            doc_date=when,
        )
        approve_checking(
            doc, docs, src.holds_cash and D(money) > selectors.financial_account_balance(src.pk)
        )
    elif kind == "vcn":
        doc = buying.create_credit_note(
            actor=owner,
            vendor_id=vendor.pk,
            doc_date=when,
            kind="goods",
            lines=[{"item_id": w["pitem"].pk, "quantity": f"{1 + a % 9}", "rate": "3.10"}],
        )
        approve_checking(doc, docs, False)
    elif kind == "vcn_d":
        approve_checking(
            buying.create_credit_note(
                actor=owner, vendor_id=vendor.pk, doc_date=when, kind="discount", amount=money
            ),
            docs,
            False,
        )
    elif kind == "rev":
        for known in docs:
            known.refresh_from_db()
        approved = [d for d in docs if d.status == Status.APPROVED]
        if not approved:
            return
        target = approved[a % len(approved)]
        try:
            approvals.reverse(target, actor=owner, reason="r")
        except ApprovalError:  # overdraft, or FR-A10 (invoice with approved returns)
            target.refresh_from_db()
            assert target.status == Status.APPROVED
            if isinstance(target, Invoice):
                assert SalesReturn.objects.filter(invoice=target, status=Status.APPROVED).exists()
        else:
            if isinstance(target, Invoice):
                assert not SalesReturn.objects.filter(
                    invoice=target, status=Status.APPROVED
                ).exists()


def _fresh(doc: Any) -> bool:
    doc.refresh_from_db()
    return bool(doc.status == Status.APPROVED)


@settings(
    max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(ops=ops_st)
def test_random_purchases_returns_and_refunds_keep_the_books_sound(
    farm_a: Farm, farm_b: Farm, ops: list[tuple[int, str, int, int, int]]
) -> None:
    worlds = {0: world5(farm_a), 1: world5(farm_b)}
    farms = {0: farm_a, 1: farm_b}
    docs: dict[int, list[Any]] = defaultdict(list)
    for which, kind, a, b, c in ops:
        with farm_context(farms[which]):
            step(worlds[which], docs[which], kind, a, b, c)
        check_m5(farms[which], worlds[which])
    for which in (0, 1):
        check_m5(farms[which], worlds[which])
