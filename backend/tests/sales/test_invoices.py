"""Invoices and customer opening balances (FR-S1..S7, FR-C5): pricing, posting, editing, locks."""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.approvals import services as approvals
from apps.approvals.models import Status
from apps.approvals.registry import all_types
from apps.audit.models import AuditEvent
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.ledger import selectors
from apps.ledger.models import JournalLine
from apps.masters import services as masters
from apps.masters.models import Customer, Item
from apps.sales import services as sales
from apps.sales.models import CustomerOpeningBalance, Invoice
from apps.sales.services import SalesError
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
DAY = datetime.date(2026, 11, 5)
D = Decimal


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


def egg(name: str = "L1", rate: str = "4000.00", **parts: int) -> dict:  # type: ignore[type-arg]
    with_item = Item.objects.get(name=name)
    return {"item_id": with_item.pk, "rate": rate, "parts": parts or {"box": 1, "tray": 6}}


def feed(rate: str = "1850.00", bags: int = 3) -> dict:  # type: ignore[type-arg]
    return {"item_id": Item.objects.get(name="Feed Bags").pk, "rate": rate, "parts": {"bag": bags}}


def make_invoice(admin, customer, lines=None, **kw):  # type: ignore[no-untyped-def]
    return sales.create_invoice(
        actor=admin,
        customer_id=customer.pk,
        doc_date=kw.pop("doc_date", DAY),
        lines=lines if lines is not None else [egg()],
        **kw,
    )


# --- creating -------------------------------------------------------------------------------


def test_the_srs_example_and_a_pending_numbered_invoice(farm, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        inv = make_invoice(admin, customer)
        assert inv.number == "INV-20261105-001" and inv.status == Status.PENDING
        assert inv.lines_total == inv.net_total == D("6000.00")  # 1 Box + 6 Trays at 4000
        line = inv.lines.get()
        assert {p.unit.code: p.quantity for p in line.parts.all()} == {
            "box": 1,
            "tray": 6,
        }  # as typed
        assert inv.journal_entry_id is None  # nothing posts before approval
        assert selectors.customer_balance(customer.pk) == D("0.00")


def test_two_farms_both_start_at_001(farm, farm_b: Farm, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm_b):
        apply_starter_template()
    admin_b = make_member(farm_b, "adm", role="admin")
    with farm_context(farm_b):
        cust_b = masters.create_customer(actor=admin_b, name="B")
        assert make_invoice(admin_b, cust_b).number == "INV-20261105-001"
    with farm_context(farm):
        assert make_invoice(admin, customer).number == "INV-20261105-001"


def test_mixed_egg_and_feed_lines_are_priced_separately(farm, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        inv = make_invoice(admin, customer, [egg(), egg("L4", "3000.00", tray=2, egg=15), feed()])
        amounts = [ln.amount for ln in inv.lines.order_by("position")]
        assert amounts == [D("6000.00"), D("625.00"), D("5550.00")]  # 3000 x 75 eggs / 360
        assert inv.lines_total == D("12175.00")


@pytest.mark.parametrize(
    "bad",
    [
        {"lines": []},
        {"lines": [{"item_id": 999999, "rate": "1.00", "parts": {"box": 1}}]},
        {"lines": "nope"},
    ],
)
def test_invalid_line_sets_are_refused(farm, admin, customer, bad) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm), pytest.raises(SalesError):
        sales.create_invoice(actor=admin, customer_id=customer.pk, doc_date=DAY, **bad)


def test_unit_rules_per_item_kind_and_quantities(farm, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        cases = [
            egg(bag=1),  # eggs cannot be sold in bags
            egg(parts_placeholder=1) if False else {**egg(), "parts": {"box": 1, "bag": 1}},
            {**feed(), "parts": {"box": 1}},  # feed only in bags
            {**egg(), "parts": {}},  # nothing typed
            {**egg(), "parts": {"box": 0, "tray": 0, "egg": 0}},
            {**egg(), "parts": {"box": "1.5"}},
            {**egg(), "parts": {"box": -1}},
            {**egg(), "parts": {"box": True}},
            {**egg(), "rate": "0.00"},
            {**egg(), "rate": "12.345"},
            {**egg(), "rate": "abc"},
        ]
        for line in cases:
            with pytest.raises(SalesError):
                make_invoice(admin, customer, [line])
        assert Invoice.objects.count() == 0  # nothing half-created


def test_inactive_customer_and_item_are_refused(farm, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        masters.set_item_active(Item.objects.get(name="L4"), actor=admin, active=False)
        with pytest.raises(SalesError):
            make_invoice(admin, customer, [egg("L4")])
        masters.set_customer_active(customer, actor=admin, active=False)
        with pytest.raises(SalesError):
            make_invoice(admin, customer)
        walk_in = Customer.objects.get(is_walk_in=True)
        assert make_invoice(admin, walk_in).customer_id == walk_in.pk  # anonymous sales allowed


def test_discount_rules(farm, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        ok = make_invoice(admin, customer, discount="500.00")
        assert ok.discount == D("500.00") and ok.net_total == D("5500.00")
        for bad in ("6000.00", "6000.01", "-1.00", "1.005", "abc"):
            with pytest.raises(SalesError):
                make_invoice(admin, customer, discount=bad)
        assert make_invoice(admin, customer, discount="").discount == D("0.00")


def test_a_non_member_cannot_create(farm, customer) -> None:  # type: ignore[no-untyped-def]
    from apps.accounts.models import Person

    stranger = Person.objects.create_person(password="correct-horse-1")
    with farm_context(farm), pytest.raises(approvals.ApprovalError):
        make_invoice(stranger, customer)


# --- posting --------------------------------------------------------------------------------


def posted(entry) -> set[tuple[str, Decimal, Decimal, int | None]]:  # type: ignore[no-untyped-def]
    return {
        (ln.account.code, ln.debit, ln.credit, ln.customer_id)
        for ln in JournalLine.objects.filter(entry=entry).select_related("account")
    }


def test_approval_posts_receivable_sales_feed_and_discount(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        inv = make_invoice(admin, customer, [egg(), feed()], discount="250.00")
        approved = approvals.approve(inv, actor=owner)
        assert posted(approved.journal_entry) == {
            ("1200", D("11300.00"), D("0.00"), customer.pk),  # 6000 + 5550 - 250
            ("4200", D("250.00"), D("0.00"), None),  # Sales keep the full line value
            ("4000", D("0.00"), D("6000.00"), None),
            ("4010", D("0.00"), D("5550.00"), None),
        }
        assert selectors.customer_balance(customer.pk) == D("11300.00")
        assert dict(selectors.trial_balance(DAY))["4000"] == D("-6000.00")


def test_admin_cannot_approve_an_invoice(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        inv = make_invoice(admin, customer)
        with pytest.raises(approvals.NotOwner):
            approvals.approve(inv, actor=admin)
        assert selectors.customer_balance(customer.pk) == D("0.00")


def test_reversing_an_invoice_clears_the_customer_balance(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        inv = approvals.approve(make_invoice(admin, customer), actor=owner)
        approvals.reverse(inv, actor=owner, reason="wrong customer")
        assert selectors.customer_balance(customer.pk) == D("0.00")


def test_invoice_approval_locks_the_customer_before_the_invoice(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        inv = make_invoice(admin, customer)
        with CaptureQueriesContext(connection) as ctx:
            approvals.approve(inv, actor=owner)
    locks = [q["sql"] for q in ctx.captured_queries if "FOR UPDATE" in q["sql"]]
    order = ["customer" if "masters_customer" in q else "invoice" for q in locks]
    assert order.index("customer") < order.index("invoice")


# --- editing a pending invoice (FR-S5) -------------------------------------------------------


def test_editing_lines_recomputes_totals_and_audits_old_and_new_lines(
    farm, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        inv = make_invoice(admin, customer, discount="100.00")
        edited = approvals.edit_pending(inv, actor=admin, lines=[egg(box=2)], memo="fixed")
        assert edited.lines_total == D("8000.00") and edited.net_total == D("7900.00")
        assert edited.lines.count() == 1 and edited.lines.get().parts.get().quantity == 2
        event = AuditEvent.objects.get(action="document.edited")
        assert "1 box,6 tray" in event.before["lines"] or "6 tray" in event.before["lines"]
        assert "2 box" in event.after["lines"]
        assert event.before["memo"] == "" and event.after["memo"] == "fixed"


def test_an_edit_that_breaks_a_rule_changes_nothing(farm, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        inv = make_invoice(admin, customer, discount="5000.00")
        with pytest.raises(SalesError):  # new lines total 4000, discount 5000 no longer fits
            approvals.edit_pending(inv, actor=admin, lines=[egg(box=1)])
        fresh = Invoice.objects.get(pk=inv.pk)
        assert fresh.lines_total == D("6000.00") and fresh.lines.get().parts.count() == 2
        assert not AuditEvent.objects.filter(action="document.edited").exists()
        with pytest.raises(SalesError):
            approvals.edit_pending(inv, actor=admin, lines=[])


def test_changing_the_customer_locks_both_customers_first(farm, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        other = masters.create_customer(actor=admin, name="Other")
        inv = make_invoice(admin, customer)
        with CaptureQueriesContext(connection) as ctx:
            approvals.edit_pending(inv, actor=admin, customer=other.pk)
        locks = [q["sql"] for q in ctx.captured_queries if "FOR UPDATE" in q["sql"]]
        assert "masters_customer" in locks[0]
        assert str(customer.pk) in locks[0] and str(other.pk) in locks[0]
        assert Invoice.objects.get(pk=inv.pk).customer_id == other.pk
        masters.set_customer_active(other, actor=admin, active=False)
        with pytest.raises(SalesError):
            approvals.edit_pending(inv, actor=admin, customer=other.pk)


def test_an_approved_invoice_is_never_edited(farm, owner, admin, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        inv = approvals.approve(make_invoice(admin, customer), actor=owner)
        with pytest.raises(approvals.InvalidState):
            approvals.edit_pending(inv, actor=admin, memo="sneaky")


# --- customer opening balance (FR-C5) ---------------------------------------------------------


def test_opening_balance_posts_receivable_against_opening_equity(
    farm, owner, admin, customer
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        ob = sales.create_opening_balance(
            actor=admin, customer_id=customer.pk, doc_date=DAY, amount="1234.50"
        )
        assert ob.number == "OB-20261105-001"
        for bad in ("0.00", "-5.00", "1.005", ""):
            with pytest.raises(SalesError):
                sales.create_opening_balance(
                    actor=admin, customer_id=customer.pk, doc_date=DAY, amount=bad
                )
        done = approvals.approve(ob, actor=owner)
        assert posted(done.journal_entry) == {
            ("1200", D("1234.50"), D("0.00"), customer.pk),
            ("3900", D("0.00"), D("1234.50"), None),
        }
        assert CustomerOpeningBalance.objects.count() == 1


# --- guards -----------------------------------------------------------------------------------


def test_every_document_type_has_a_per_farm_number_constraint(farm) -> None:  # type: ignore[no-untyped-def]
    for doc_type, model in all_types().items():
        unique = [
            c for c in model._meta.constraints if getattr(c, "fields", None) == ("farm", "number")
        ]
        assert unique, f"{doc_type} lacks UNIQUE (farm, number)"
