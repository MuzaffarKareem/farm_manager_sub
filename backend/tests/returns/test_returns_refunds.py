"""RET (FR-R1..R4), RFD (FR-P5), FR-A10: shapes, limits, FIFO effect, races, API."""

from __future__ import annotations

import datetime
import threading
from decimal import Decimal

import pytest
from django.db import connection
from django.test import Client

from apps.approvals import services as approvals
from apps.approvals.models import Status
from apps.approvals.services import InvalidState, NotOwner, Overdraft
from apps.cash import services as cash_services
from apps.cash.models import FinancialAccount
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.ledger import selectors as ledger
from apps.ledger.models import JournalLine
from apps.masters import services as masters
from apps.masters.models import Item
from apps.payments import selectors, services
from apps.payments.models import CustomerRefund
from apps.payments.services import PaymentError
from apps.returns import services as returns
from apps.returns.models import SalesReturn
from apps.returns.services import ReturnError
from apps.sales import services as sales
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
D = Decimal
DAY = datetime.date(2026, 11, 5)


@pytest.fixture
def farm(farm_a: Farm) -> Farm:
    with farm_context(farm_a):
        apply_starter_template()
    return farm_a


@pytest.fixture
def owner(farm: Farm):  # type: ignore[no-untyped-def]
    return make_member(farm, "owner", role="owner")


@pytest.fixture
def admin(farm: Farm):  # type: ignore[no-untyped-def]
    return make_member(farm, "adm", role="admin")


@pytest.fixture
def customer(farm: Farm, admin):  # type: ignore[no-untyped-def]
    with farm_context(farm):
        return masters.create_customer(actor=admin, name="Ali")


def cash() -> FinancialAccount:
    return FinancialAccount.objects.get(kind="farm_cash")


def fund(owner, amount: str = "5000.00") -> None:  # type: ignore[no-untyped-def]
    doc = cash_services.create_opening_balance(
        actor=owner, financial_account_id=cash().pk, amount=amount, doc_date=DAY
    )
    approvals.approve(doc, actor=owner)


def inv(admin, customer, parts=None, rate="100.00", item="L1", day=DAY, **kw):  # type: ignore[no-untyped-def]
    return sales.create_invoice(
        actor=admin,
        customer_id=customer.pk,
        doc_date=day,
        lines=[
            {"item_id": Item.objects.get(name=item).pk, "rate": rate, "parts": parts or {"box": 10}}
        ],
        **kw,
    )


def ret(actor, invoice, parts=None, rate="100.00", item="L1", day=DAY, **kw):  # type: ignore[no-untyped-def]
    return returns.create_return(
        actor=actor,
        invoice_id=invoice.pk,
        doc_date=day,
        lines=[
            {"item_id": Item.objects.get(name=item).pk, "rate": rate, "parts": parts or {"box": 1}}
        ],
        **kw,
    )


def pay(actor, customer, amount, day=DAY):  # type: ignore[no-untyped-def]
    return services.create_payment(
        actor=actor,
        customer_id=customer.pk,
        financial_account_id=cash().pk,
        amount=amount,
        doc_date=day,
    )


def refund(actor, customer, amount, **kw):  # type: ignore[no-untyped-def]
    return services.create_refund(
        actor=actor,
        customer_id=customer.pk,
        financial_account_id=cash().pk,
        amount=amount,
        doc_date=kw.pop("day", DAY),
        **kw,
    )


def shape(doc):  # type: ignore[no-untyped-def]
    return {
        (ln.account.code, ln.debit, ln.credit, ln.customer_id)
        for ln in JournalLine.objects.filter(entry=doc.journal_entry).select_related("account")
    }


# --- returns ------------------------------------------------------------------------------------


def test_return_posts_dr_4100_cr_1200_and_reduces_what_the_customer_owes(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        i = approvals.approve(inv(admin, customer), actor=owner)  # 1000
        r = ret(admin, i, parts={"box": 1, "tray": 6})  # 1.5 boxes at 100 = 150
        assert r.number == "RET-20261105-001" and r.amount == D("150.00")
        assert ledger.customer_balance(customer.pk) == D("1000.00")  # pending posts nothing
        done = approvals.approve(r, actor=owner)
        assert shape(done) == {
            ("4100", D("150.00"), D("0.00"), None),
            ("1200", D("0.00"), D("150.00"), customer.pk),
        }
        assert ledger.customer_balance(customer.pk) == D("850.00")
        assert done.describe() == f"Ali: return 150.00 against {i.number}"


def test_return_is_credited_to_its_own_invoice_before_older_ones(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        old = approvals.approve(inv(admin, customer, day=DAY), actor=owner)  # 1000
        new = approvals.approve(
            inv(admin, customer, day=DAY + datetime.timedelta(days=1)), actor=owner
        )
        approvals.approve(ret(admin, new, day=DAY + datetime.timedelta(days=2)), actor=owner)  # 100
        s = {d.key: d for d in selectors.customer_allocation(customer.pk).debits}
        assert s[f"INV{new.pk}"].due == D("900.00") and s[f"INV{old.pk}"].due == D("1000.00")
        approvals.approve(
            pay(admin, customer, "1000.00", DAY + datetime.timedelta(days=3)), actor=owner
        )
        s = {d.key: d for d in selectors.customer_allocation(customer.pk).debits}
        assert s[f"INV{old.pk}"].status == "paid" and s[f"INV{new.pk}"].due == D("900.00")


def test_return_beyond_what_was_sold_is_refused_per_item_and_counts_earlier_returns(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        i = approvals.approve(inv(admin, customer, parts={"box": 1}), actor=owner)  # 360 eggs
        approvals.approve(ret(admin, i, parts={"egg": 350}), actor=owner)
        with pytest.raises(ReturnError, match="only 10 left"):
            ret(admin, i, parts={"egg": 11})
        ret(admin, i, parts={"egg": 10})  # exactly the rest: allowed, now pending
        with pytest.raises(ReturnError, match="only 0 left"):
            ret(admin, i, parts={"egg": 1})  # the pending one counts too
        with pytest.raises(ReturnError, match="not on"):
            ret(admin, i, item="L4", parts={"egg": 1})


def test_return_money_cannot_exceed_the_invoice_net_total(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        i = approvals.approve(
            inv(admin, customer, parts={"box": 2}, discount="50.00"), actor=owner
        )  # net 150
        with pytest.raises(ReturnError, match="more than the 150.00"):
            ret(admin, i, parts={"box": 2})  # goods fit, but 200 > 150
        assert ret(admin, i, parts={"box": 1}).amount == D("100.00")
        with pytest.raises(ReturnError, match="more than the 50.00"):
            ret(admin, i, parts={"box": 1})


def test_return_rate_is_editable_and_feed_bags_can_come_back(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        i = approvals.approve(
            inv(admin, customer, parts={"bag": 4}, rate="250.00", item="Feed Bags"), actor=owner
        )
        r = ret(admin, i, parts={"bag": 3}, rate="200.00", item="Feed Bags")
        assert r.amount == D("600.00")
        with pytest.raises(ReturnError, match="only 1 left"):
            ret(admin, i, parts={"bag": 2}, item="Feed Bags")


def test_only_approved_invoices_take_returns_and_not_before_their_date(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        pending = inv(admin, customer)
        with pytest.raises(ReturnError, match="only approved invoices"):
            ret(admin, pending)
        i = approvals.approve(pending, actor=owner)
        with pytest.raises(ReturnError, match="before its invoice"):
            ret(admin, i, day=DAY - datetime.timedelta(days=1))


def test_pending_return_edit_is_checked_and_owner_only_approval(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        i = approvals.approve(inv(admin, customer, parts={"box": 1}), actor=owner)
        r = ret(admin, i, parts={"egg": 100})
        item = Item.objects.get(name="L1").pk
        approvals.edit_pending(
            r, actor=admin, lines=[{"item_id": item, "rate": "100.00", "parts": {"egg": 360}}]
        )
        r.refresh_from_db()
        assert r.amount == D("100.00")  # edit may use the whole invoice, it excludes itself
        with pytest.raises(ReturnError):
            approvals.edit_pending(
                r, actor=admin, lines=[{"item_id": item, "rate": "100.00", "parts": {"egg": 361}}]
            )
        with pytest.raises(NotOwner):
            approvals.approve(r, actor=admin)


def test_invoice_with_approved_returns_cannot_be_reversed_until_returns_are(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        i = approvals.approve(inv(admin, customer), actor=owner)
        r = approvals.approve(ret(admin, i), actor=owner)
        with pytest.raises(InvalidState, match="approved returns"):
            approvals.reverse(i, actor=owner, reason="mistake")
        approvals.reverse(r, actor=owner, reason="not returned after all")
        approvals.reverse(i, actor=owner, reason="mistake")
        assert ledger.customer_balance(customer.pk) == D("0.00")


def test_pending_return_does_not_block_reversal_but_then_cannot_be_approved(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        i = approvals.approve(inv(admin, customer), actor=owner)
        r = ret(admin, i)
        approvals.reverse(i, actor=owner, reason="mistake")
        with pytest.raises(InvalidState, match="cannot take a return"):
            approvals.approve(r, actor=owner)
        assert SalesReturn.objects.get(pk=r.pk).status == Status.PENDING


def test_reversing_a_return_restores_the_invoice_and_the_limits(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        i = approvals.approve(inv(admin, customer, parts={"box": 1}), actor=owner)
        r = approvals.approve(ret(admin, i, parts={"box": 1}), actor=owner)
        assert selectors.invoice_settlement([customer.pk])[i.pk]["paid_status"] == "paid"
        approvals.reverse(r, actor=owner, reason="wrong")
        assert selectors.invoice_settlement([customer.pk])[i.pk]["paid_status"] == "unpaid"
        ret(admin, i, parts={"box": 1})  # the eggs are returnable again


def test_return_of_a_paid_invoice_becomes_customer_credit(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner)
        i = approvals.approve(inv(admin, customer, parts={"box": 2}), actor=owner)  # 200
        approvals.approve(pay(admin, customer, "200.00"), actor=owner)
        assert selectors.customer_credit(customer.pk) == D("0.00")
        approvals.approve(ret(admin, i, parts={"box": 1}), actor=owner)
        assert selectors.customer_credit(customer.pk) == D("100.00")
        assert ledger.customer_balance(customer.pk) == D("-100.00")


def test_two_simultaneous_approvals_cannot_both_use_the_same_eggs(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    """Both pass the typing check by editing (the second is typed while the first is pending but
    then edited); the approval check, under the invoice lock, lets only one through."""
    with farm_context(farm):
        i = approvals.approve(inv(admin, customer, parts={"box": 1}), actor=owner)
        first = ret(admin, i, parts={"egg": 200})
        second = ret(admin, i, parts={"egg": 100})
        # both are individually valid now; make each claim 300 by direct row edit so that only
        # the approval-time check can stop the pair (typing-time checks are bypassed on purpose)
        for doc in (first, second):
            SalesReturn.objects.filter(pk=doc.pk).update(amount=D("83.33"))
        from apps.returns.models import ReturnLinePart

        ReturnLinePart.objects.filter(line__sales_return__in=[first, second]).update(quantity=300)
        farm_id, ids = farm.pk, [first.pk, second.pk]
    results: list[str] = []
    barrier = threading.Barrier(2)

    def go(pk: int) -> None:
        try:
            with farm_context(Farm.objects.get(pk=farm_id)):
                doc = SalesReturn.objects.get(pk=pk)
                barrier.wait(timeout=10)
                approvals.approve(doc, actor=owner)
                results.append("ok")
        except InvalidState:
            results.append("refused")
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=(pk,)) for pk in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert sorted(results) == ["ok", "refused"]


# --- refunds ------------------------------------------------------------------------------------


def test_refund_pays_credit_back_dr_1200_cr_cash(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner)
        approvals.approve(pay(admin, customer, "300.00"), actor=owner)  # all credit
        r = refund(admin, customer, "120.00")
        assert r.number == "RFD-20261105-001"
        done = approvals.approve(r, actor=owner)
        assert shape(done) == {
            ("1200", D("120.00"), D("0.00"), customer.pk),
            ("1010", D("0.00"), D("120.00"), None),
        }
        assert selectors.customer_credit(customer.pk) == D("180.00")
        assert ledger.financial_account_balance(cash().pk) == D("5180.00")
        assert done.describe() == "Ali: refund 120.00 from Farm Cash"


def test_refund_never_more_than_credit_even_with_pending_refunds(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner)
        with pytest.raises(PaymentError, match="credit is 0.00"):
            refund(admin, customer, "1.00")
        approvals.approve(pay(admin, customer, "300.00"), actor=owner)
        refund(admin, customer, "200.00")
        with pytest.raises(PaymentError, match="credit is 100.00"):
            refund(admin, customer, "150.00")  # the pending 200 is already spoken for
        refund(admin, customer, "100.00")


def test_refund_is_rechecked_at_approval_after_credit_shrinks(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner)
        p = approvals.approve(pay(admin, customer, "300.00"), actor=owner)
        r = refund(admin, customer, "300.00")
        approvals.reverse(p, actor=owner, reason="bounced")  # the credit is gone
        with pytest.raises(InvalidState, match="credit is 0.00"):
            approvals.approve(r, actor=owner)
        assert CustomerRefund.objects.get(pk=r.pk).status == Status.PENDING


def test_new_invoice_uses_credit_before_a_refund_could_and_statuses_stay_consistent(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner)
        approvals.approve(pay(admin, customer, "500.00"), actor=owner)
        approvals.approve(
            approvals.approve(refund(admin, customer, "200.00"), actor=owner)
            and inv(admin, customer, parts={"box": 3}),
            actor=owner,
        )  # 300 invoice
        assert selectors.customer_credit(customer.pk) == D("0.00")
        assert ledger.customer_balance(customer.pk) == D("0.00")
        assert {
            s.status
            for s in selectors.customer_allocation(customer.pk).debits
            if s.key.startswith("INV")
        } == {"paid"}


def test_refund_cannot_overdraw_cash_and_owner_only(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, "50.00")
        approvals.approve(pay(admin, customer, "300.00"), actor=owner)
        approvals.approve(
            cash_services.create_transfer(
                actor=owner,
                from_account_id=cash().pk,
                to_account_id=cash_services.add_bank_account(actor=owner, name="Bank").pk,
                amount="340.00",
                doc_date=DAY,
            ),
            actor=owner,
        )
        r = refund(admin, customer, "100.00")
        with pytest.raises(NotOwner):
            approvals.approve(r, actor=admin)
        with pytest.raises(Overdraft):
            approvals.approve(r, actor=owner)


# --- API ----------------------------------------------------------------------------------------


def login(host: str, user: str) -> Client:
    c = Client()
    r = c.post(
        "/api/auth/login/",
        {"username": user, "password": "correct-horse-1"},
        content_type="application/json",
        HTTP_HOST=host,
    )
    assert r.status_code == 200
    return c


def call(c: Client, method: str, path: str, host: str, data=None, key: str | None = None):  # type: ignore[no-untyped-def]
    extra = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    return getattr(c, method)(
        path,
        data if data is not None else {},
        content_type="application/json",
        HTTP_HOST=host,
        **extra,
    )


A, B = "farm-a.localhost", "farm-b.localhost"


def test_api_returns_and_refunds(farm, owner, admin, customer, farm_b: Farm) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner)
        i = approvals.approve(inv(admin, customer, parts={"box": 2}), actor=owner)
        cash_id, item_id, cid = cash().pk, Item.objects.get(name="L1").pk, customer.pk
    make_member(farm_b, "boss-b", role="owner")
    with farm_context(farm_b):
        apply_starter_template()
    o, a = login(A, "owner"), login(A, "adm")
    can = call(o, "get", f"/api/returns/returnable/?invoice={i.pk}", A).json()
    assert (
        can["items"][0]["left"] == 720
        and can["items"][0]["rate"] == "100.00"
        and can["money_left"] == "200.00"
    )
    body = {
        "invoice_id": i.pk,
        "doc_date": "2026-11-06",
        "approve_now": True,
        "lines": [{"item_id": item_id, "rate": "100.00", "parts": {"box": 1}}],
    }
    r = call(o, "post", "/api/returns/", A, body, key="r1")
    assert (
        r.status_code == 201
        and r.json()["status"] == "approved"
        and r.json()["lines"][0]["parts"] == {"box": 1}
    )
    assert call(o, "post", "/api/returns/", A, body, key="r1").json()["id"] == r.json()["id"]
    over = {**body, "lines": [{"item_id": item_id, "rate": "100.00", "parts": {"box": 2}}]}
    assert call(o, "post", "/api/returns/", A, over, key="r2").status_code == 400
    assert call(
        o, "post", f"/api/approvals/{i.pk}/reverse/", A, {"doc_type": "INV", "reason": "x"}
    ).status_code in (400, 409, 404)
    pend = call(
        a,
        "post",
        "/api/returns/",
        A,
        {
            **body,
            "approve_now": True,
            "lines": [{"item_id": item_id, "rate": "100.00", "parts": {"box": 1}}],
        },
        key="r3",
    )
    assert pend.json()["status"] == "pending"
    assert (
        call(a, "patch", f"/api/returns/{pend.json()['id']}/", A, {"memo": "x"}).json()["memo"]
        == "x"
    )
    assert call(o, "get", f"/api/returns/?invoice={i.pk}", A).json()["count"] == 2

    # refunds
    call(
        o,
        "post",
        "/api/payments/",
        A,
        {
            "customer_id": cid,
            "financial_account_id": cash_id,
            "amount": "250.00",
            "doc_date": "2026-11-07",
            "approve_now": True,
        },
        key="p1",
    )
    rf = {
        "customer_id": cid,
        "financial_account_id": cash_id,
        "amount": "100.00",
        "doc_date": "2026-11-08",
        "approve_now": True,
    }
    out = call(o, "post", "/api/payments/refunds/", A, rf, key="f1")
    assert out.status_code == 201 and out.json()["status"] == "approved"
    too_much = call(o, "post", "/api/payments/refunds/", A, {**rf, "amount": "9999.00"}, key="f2")
    assert too_much.status_code == 400 and "credit" in too_much.json()["detail"].lower()
    assert call(o, "get", "/api/payments/refunds/", A).json()["total"] == "100.00"
    ob = login(B, "boss-b")
    assert call(ob, "get", f"/api/returns/{r.json()['id']}/", B).status_code == 404
    assert call(ob, "get", "/api/payments/refunds/", B).json()["rows"] == []
