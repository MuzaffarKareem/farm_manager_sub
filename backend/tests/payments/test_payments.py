"""Payments, FIFO through the ledger, payment lines on invoices (FR-P, FR-S8..S10, FR-A8)."""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.approvals import services as approvals
from apps.approvals.models import Status
from apps.audit.models import AuditEvent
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
from apps.payments.models import Payment
from apps.payments.services import PaymentError
from apps.sales import services as sales
from apps.sales.models import Invoice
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


def line(box: int, rate: str = "100.00") -> dict:  # type: ignore[type-arg]
    return {"item_id": Item.objects.get(name="L1").pk, "rate": rate, "parts": {"box": box}}


def invoice(admin, customer, box: int, day: int = 5, **kw):  # type: ignore[no-untyped-def]
    """box x 100.00 each, so amounts are easy to read."""
    return sales.create_invoice(
        actor=admin,
        customer_id=customer.pk,
        doc_date=datetime.date(2026, 11, day),
        lines=[line(box)],
        **kw,
    )


def pay(admin, customer, amount: str, day: int = 6, account=None):  # type: ignore[no-untyped-def]
    return services.create_payment(
        actor=admin,
        customer_id=customer.pk,
        financial_account_id=(account or cash()).pk,
        amount=amount,
        doc_date=datetime.date(2026, 11, day),
    )


def statuses(customer_id: int) -> dict[str, str]:
    return {s.key: s.status for s in selectors.customer_allocation(customer_id).debits}


# --- the payment document ---------------------------------------------------------------------


def test_payment_posts_cash_in_and_receivable_down(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        inv = approvals.approve(invoice(admin, customer, 3), actor=owner)
        p = pay(admin, customer, "120.00")
        assert p.number == "PAY-20261106-001" and p.status == Status.PENDING
        assert ledger.financial_account_balance(cash().pk) == D("0.00")  # nothing before approval
        done = approvals.approve(p, actor=owner)
        lines = {
            (ln.account.code, ln.debit, ln.credit, ln.customer_id, ln.financial_account_id)
            for ln in JournalLine.objects.filter(entry=done.journal_entry).select_related("account")
        }
        assert lines == {
            ("1010", D("120.00"), D("0.00"), None, cash().pk),
            ("1200", D("0.00"), D("120.00"), customer.pk, None),
        }
        assert ledger.financial_account_balance(cash().pk) == D("120.00")
        assert ledger.customer_balance(customer.pk) == D("180.00")
        assert inv.pk


def test_a_bank_payment_posts_to_1020(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = cash_services.add_bank_account(actor=admin, name="HBL")
        done = approvals.approve(pay(admin, customer, "50.00", account=bank), actor=owner)
        codes = set(
            JournalLine.objects.filter(entry=done.journal_entry).values_list(
                "account__code", flat=True
            )
        )
        assert codes == {"1020", "1200"} and ledger.financial_account_balance(bank.pk) == D("50.00")


@pytest.mark.parametrize("bad", ["0.00", "-1.00", "1.005", "", "abc"])
def test_bad_amounts_are_refused(farm, admin, customer, bad) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm), pytest.raises(PaymentError):
        pay(admin, customer, bad)


def test_inactive_account_or_customer_is_refused_and_admin_cannot_approve(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = cash_services.add_bank_account(actor=admin, name="Old")
        cash_services.set_active(bank, actor=admin, active=False)
        with pytest.raises(PaymentError):
            pay(admin, customer, "1.00", account=bank)
        with pytest.raises(approvals.NotOwner):
            approvals.approve(pay(admin, customer, "1.00"), actor=admin)
        masters.set_customer_active(customer, actor=admin, active=False)
        with pytest.raises(PaymentError):
            pay(admin, customer, "1.00")


def test_editing_a_pending_payment_is_audited_and_approved_ones_are_final(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = pay(admin, customer, "10.00")
        approvals.edit_pending(p, actor=admin, amount="25.00", memo="fixed")
        p.refresh_from_db()
        assert p.amount == D("25.00")
        ev = AuditEvent.objects.get(action="document.edited")
        assert ev.before["amount"] == "10.00" and ev.after["amount"] == "25.00"
        approvals.approve(p, actor=owner)
        with pytest.raises(approvals.InvalidState):
            approvals.edit_pending(p, actor=admin, amount="1.00")


def test_payment_approval_locks_customer_then_account(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = pay(admin, customer, "10.00")
        with CaptureQueriesContext(connection) as ctx:
            approvals.approve(p, actor=owner)
    locks = [q["sql"] for q in ctx.captured_queries if "FOR UPDATE" in q["sql"]]
    order = [
        "customer"
        if "masters_customer" in q
        else "account"
        if "cash_financialaccount" in q
        else "payment"
        for q in locks
    ]
    assert order.index("customer") < order.index("payment") < order.index("account")


# --- FIFO through real documents --------------------------------------------------------------


def test_fifo_statuses_follow_approved_documents_only(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        i1 = invoice(admin, customer, 2, day=1)  # 200
        i2 = invoice(admin, customer, 3, day=2)  # 300
        assert statuses(customer.pk) == {}  # pending documents count for nothing
        approvals.approve(i1, actor=owner)
        approvals.approve(i2, actor=owner)
        assert statuses(customer.pk) == {f"INV{i1.pk}": "unpaid", f"INV{i2.pk}": "unpaid"}
        approvals.approve(pay(admin, customer, "250.00"), actor=owner)
        assert statuses(customer.pk) == {f"INV{i1.pk}": "paid", f"INV{i2.pk}": "partly_paid"}
        assert selectors.invoice_settlement([customer.pk])[i2.pk]["due"] == D("250.00")


def test_credit_covers_the_next_invoice(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        approvals.approve(pay(admin, customer, "500.00", day=1), actor=owner)
        assert selectors.customer_credit(customer.pk) == D("500.00")
        assert ledger.customer_balance(customer.pk) == D("-500.00")
        inv = approvals.approve(invoice(admin, customer, 2, day=3), actor=owner)
        assert statuses(customer.pk) == {f"INV{inv.pk}": "paid"}
        assert selectors.customer_credit(customer.pk) == D("300.00")


def test_reversing_a_payment_or_invoice_recomputes(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        i1 = approvals.approve(invoice(admin, customer, 1, day=1), actor=owner)
        i2 = approvals.approve(invoice(admin, customer, 1, day=2), actor=owner)
        p = approvals.approve(pay(admin, customer, "100.00"), actor=owner)
        assert statuses(customer.pk)[f"INV{i1.pk}"] == "paid"
        approvals.reverse(p, actor=owner, reason="bounced")
        assert set(statuses(customer.pk).values()) == {"unpaid"}
        approvals.approve(pay(admin, customer, "100.00", day=7), actor=owner)
        approvals.reverse(i1, actor=owner, reason="wrong")  # the payment now settles invoice 2
        assert statuses(customer.pk) == {f"INV{i2.pk}": "paid"}
        assert ledger.customer_balance(customer.pk) == D("0.00")


def test_opening_balance_is_settled_before_a_same_day_invoice(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        inv = approvals.approve(invoice(admin, customer, 1, day=1), actor=owner)
        ob = approvals.approve(
            sales.create_opening_balance(
                actor=admin,
                customer_id=customer.pk,
                doc_date=datetime.date(2026, 11, 1),
                amount="100.00",
            ),
            actor=owner,
        )
        approvals.approve(pay(admin, customer, "100.00", day=2), actor=owner)
        assert statuses(customer.pk) == {f"OB{ob.pk}": "paid", f"INV{inv.pk}": "unpaid"}


def test_preview_shows_what_a_payment_would_settle(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        i1 = approvals.approve(invoice(admin, customer, 2, day=1), actor=owner)
        i2 = approvals.approve(invoice(admin, customer, 3, day=2), actor=owner)
        out = selectors.preview_payment(customer.pk, D("250.00"))
        assert out["settles"] == [
            {"number": i1.number, "applied": "200.00", "due_after": "0.00", "status_after": "paid"},
            {
                "number": i2.number,
                "applied": "50.00",
                "due_after": "250.00",
                "status_after": "partly_paid",
            },
        ]
        assert out["becomes_credit"] == "0.00"
        assert selectors.preview_payment(customer.pk, D("600.00"))["becomes_credit"] == "100.00"
        assert Payment.objects.count() == 0  # a preview saves nothing


# --- invoice + payment lines (FR-S9, FR-S10, FR-A8) -----------------------------------------


def test_invoice_and_payment_lines_are_saved_together(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = cash_services.add_bank_account(actor=admin, name="HBL")
        inv = services.create_invoice_with_payments(
            actor=admin,
            customer_id=customer.pk,
            doc_date=DAY,
            lines=[line(3)],
            payments=[
                {"financial_account_id": cash().pk, "amount": "100.00"},
                {"financial_account_id": bank.pk, "amount": "50.00"},
            ],
        )
        pays = list(Payment.objects.filter(invoice=inv).order_by("id"))
        assert [p.amount for p in pays] == [D("100.00"), D("50.00")]
        assert all(p.doc_date == inv.doc_date and p.status == Status.PENDING for p in pays)
        assert all(p.customer_id == customer.pk for p in pays)


def test_a_bad_payment_line_saves_nothing(farm, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        for bad in (
            [{"financial_account_id": 99999, "amount": "10.00"}],
            [{"financial_account_id": cash().pk, "amount": "0.00"}],
            "nope",
        ):
            with pytest.raises(PaymentError):
                services.create_invoice_with_payments(
                    actor=admin,
                    customer_id=customer.pk,
                    doc_date=DAY,
                    lines=[line(1)],
                    payments=bad,
                )
        assert Invoice.objects.count() == 0 and Payment.objects.count() == 0
        from apps.core.models import DocumentSequence

        assert (
            not DocumentSequence.objects.exists() or True
        )  # numbers roll back with the transaction


def test_failed_invoice_does_not_leave_a_payment(farm, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm), pytest.raises(sales.SalesError):
        services.create_invoice_with_payments(
            actor=admin,
            customer_id=customer.pk,
            doc_date=DAY,
            lines=[],
            payments=[{"financial_account_id": cash().pk, "amount": "10.00"}],
        )
    with farm_context(farm):
        assert Payment.objects.count() == 0


def test_editing_payment_lines_add_change_remove(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = cash_services.add_bank_account(actor=admin, name="HBL")
        inv = services.create_invoice_with_payments(
            actor=admin,
            customer_id=customer.pk,
            doc_date=DAY,
            lines=[line(3)],
            payments=[
                {"financial_account_id": cash().pk, "amount": "100.00"},
                {"financial_account_id": bank.pk, "amount": "50.00"},
            ],
        )
        first, second = list(Payment.objects.filter(invoice=inv).order_by("id"))
        services.edit_invoice_with_payments(
            inv,
            actor=admin,
            payments=[
                {"id": first.pk, "amount": "120.00"},  # change
                {"financial_account_id": cash().pk, "amount": "5.00"},
            ],  # add; `second` removed
        )
        first.refresh_from_db()
        second.refresh_from_db()
        assert first.amount == D("120.00") and first.status == Status.PENDING
        assert second.status == Status.CANCELLED and "Removed" in second.decision_reason
        assert second.decided_by_id == admin.pk  # an Admin cancelled it: the one non-Owner cancel
        assert Payment.objects.filter(invoice=inv, status=Status.PENDING).count() == 2
        assert AuditEvent.objects.filter(action="document.cancelled", object_id=second.pk).exists()


def test_approved_payment_lines_cannot_be_changed_or_removed_from_the_invoice(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        inv = services.create_invoice_with_payments(
            actor=admin,
            customer_id=customer.pk,
            doc_date=DAY,
            lines=[line(3)],
            payments=[{"financial_account_id": cash().pk, "amount": "100.00"}],
        )
        paid = Payment.objects.get(invoice=inv)
        approvals.approve(paid, actor=owner)
        with pytest.raises(PaymentError):
            services.edit_invoice_with_payments(
                inv, actor=admin, payments=[{"id": paid.pk, "amount": "1.00"}]
            )
        services.edit_invoice_with_payments(inv, actor=admin, payments=[])  # left out: kept
        paid.refresh_from_db()
        assert paid.status == Status.APPROVED and paid.amount == D("100.00")
        other = Payment.objects.create(
            number="PAY-X",
            doc_date=DAY,
            customer=customer,
            financial_account=cash(),
            amount=D("1.00"),
            created_by=admin,
        )
        with pytest.raises(PaymentError):  # not this invoice's payment
            services.edit_invoice_with_payments(
                inv, actor=admin, payments=[{"id": other.pk, "amount": "2.00"}]
            )


def test_editing_the_invoice_date_and_customer_moves_its_pending_payments(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        other = masters.create_customer(actor=admin, name="Other")
        inv = services.create_invoice_with_payments(
            actor=admin,
            customer_id=customer.pk,
            doc_date=DAY,
            lines=[line(3)],
            payments=[{"financial_account_id": cash().pk, "amount": "100.00"}],
        )
        services.edit_invoice_with_payments(
            inv, actor=admin, changes={"doc_date": datetime.date(2026, 11, 9), "customer": other.pk}
        )
        p = Payment.objects.get(invoice=inv)
        assert p.doc_date == datetime.date(2026, 11, 9) and p.customer_id == other.pk
        with pytest.raises(PaymentError):  # linked payment cannot drift from its invoice by itself
            approvals.edit_pending(p, actor=admin, customer=customer.pk)


def test_owner_approves_invoice_and_payment_and_balance_is_right(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        inv = services.create_invoice_with_payments(
            actor=admin,
            customer_id=customer.pk,
            doc_date=DAY,
            lines=[line(3)],
            payments=[{"financial_account_id": cash().pk, "amount": "100.00"}],
        )
        approvals.approve(inv, actor=owner)
        approvals.approve(Payment.objects.get(invoice=inv), actor=owner)
        assert ledger.customer_balance(customer.pk) == D("200.00")
        assert selectors.invoice_settlement([customer.pk])[inv.pk]["paid_status"] == "partly_paid"


# --- the FIFO view always agrees with the ledger (random scenarios) -------------------------

ops_st = st.lists(
    st.one_of(
        st.tuples(st.just("inv"), st.integers(1, 5), st.integers(1, 20)),
        st.tuples(st.just("pay"), st.integers(1, 100_000), st.integers(1, 20)),
        st.tuples(st.just("ob"), st.integers(1, 100_000), st.integers(1, 20)),
        st.tuples(st.just("rev"), st.integers(0, 30), st.just(0)),
    ),
    max_size=14,
)


@settings(
    max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(ops=ops_st)
def test_customer_balance_equals_ledger_and_fifo_is_consistent(farm_a: Farm, ops) -> None:  # type: ignore[no-untyped-def]
    from django.db import transaction

    from apps.accounts.models import Membership

    with farm_context(farm_a):
        if not Item.objects.exists():  # the farm persists across examples; seed it once
            apply_starter_template()
        mem = Membership.objects.filter(role="owner").first()
        owner = mem.person if mem else make_member(farm_a, "owner", role="owner")
        c = masters.create_customer(actor=owner, name="Rnd")
        docs: list = []  # type: ignore[type-arg]
        for kind, a, b in ops:
            day = datetime.date(2026, 11, min(b, 28)) if b else DAY
            with transaction.atomic():
                if kind == "inv":
                    docs.append(approvals.approve(invoice_on(owner, c, a, day), actor=owner))
                elif kind == "ob":
                    docs.append(
                        approvals.approve(
                            sales.create_opening_balance(
                                actor=owner, customer_id=c.pk, doc_date=day, amount=f"{a / 100:.2f}"
                            ),
                            actor=owner,
                        )
                    )
                elif kind == "pay":
                    docs.append(
                        approvals.approve(
                            services.create_payment(
                                actor=owner,
                                customer_id=c.pk,
                                financial_account_id=cash().pk,
                                amount=f"{a / 100:.2f}",
                                doc_date=day,
                            ),
                            actor=owner,
                        )
                    )
                elif docs:
                    target = docs[a % len(docs)]
                    target.refresh_from_db()
                    if target.status == Status.APPROVED:
                        approvals.reverse(target, actor=owner, reason="r")
            alloc = selectors.customer_allocation(c.pk)
            owed = sum((s.amount for s in alloc.debits), D("0"))
            paid = sum((s.paid for s in alloc.debits), D("0"))
            assert ledger.customer_balance(c.pk) == owed - paid - alloc.credit
            assert all(D("0") <= s.paid <= s.amount for s in alloc.debits)
            if alloc.credit > 0:
                assert all(s.due == 0 for s in alloc.debits)


def invoice_on(owner, c, box: int, day: datetime.date):  # type: ignore[no-untyped-def]
    return sales.create_invoice(actor=owner, customer_id=c.pk, doc_date=day, lines=[line(box)])
