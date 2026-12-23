"""M3a: starter template, customers, items, financial accounts, ledger party rules (FR-C, FR-I,
FR-U, FR-K2, FR-T6). Everything runs as a restricted database login."""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction
from django.test import Client

from apps.cash import services as cash_services
from apps.cash.models import FinancialAccount
from apps.cash.services import CashError
from apps.farms.context import farm_context
from apps.farms.models import Farm, FarmProfile
from apps.farms.starter import apply_starter_template
from apps.ledger import selectors
from apps.ledger.models import JournalLine
from apps.ledger.services import LedgerError, LineSpec, post_entry
from apps.masters import services as m
from apps.masters.models import Customer, Item, ItemCategory, Unit
from apps.masters.services import MasterError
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
def admin(farm: Farm):  # type: ignore[no-untyped-def]
    return make_member(farm, "adm", role="admin")


# --- the starter template (FR-L1) -----------------------------------------------------------


def test_the_starter_template_gives_every_farm_the_same_data(farm: Farm, farm_b: Farm) -> None:
    with farm_context(farm_b):
        apply_starter_template()
    for f in (farm, farm_b):
        with farm_context(f):
            assert {(u.code, u.eggs) for u in Unit.objects.all()} == {
                ("box", 360),
                ("tray", 30),
                ("egg", 1),
                ("bag", None),
            }
            assert set(Item.objects.filter(kind="egg").values_list("name", flat=True)) == {
                "L1",
                "L4",
                "Starter",
                "Dirty",
                "Broken",
            }
            assert Item.objects.get(name="Feed Bags").kind == "feed"
            assert set(ItemCategory.objects.values_list("name", flat=True)) == {"Eggs", "Feed"}
            assert Customer.objects.filter(is_walk_in=True).count() == 1
            assert FinancialAccount.objects.get(kind="farm_cash").name == "Farm Cash"
            assert FarmProfile.objects.count() == 1


def test_the_starter_template_is_idempotent(farm: Farm) -> None:
    with farm_context(farm):
        counts = (Unit.objects.count(), Item.objects.count(), Customer.objects.count())
        apply_starter_template()
        assert counts == (Unit.objects.count(), Item.objects.count(), Customer.objects.count())


def test_one_box_is_twelve_trays_is_360_eggs() -> None:
    from apps.masters.starter import STARTER_UNITS

    eggs = {code: n for code, _, n in STARTER_UNITS}
    assert eggs["box"] == 12 * (eggs["tray"] or 0) == 360 * (eggs["egg"] or 0)


# --- customers --------------------------------------------------------------------------------


def test_customer_create_update_deactivate_are_audited(farm: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    from apps.audit.models import AuditEvent

    with farm_context(farm):
        c = m.create_customer(actor=admin, name="  Bilal  ", phone="0300", credit_limit="5000.00")
        assert c.name == "Bilal" and c.credit_limit == D("5000.00")
        m.update_customer(c, actor=admin, phone="0311", credit_limit="")
        c.refresh_from_db()
        assert c.phone == "0311" and c.credit_limit is None  # blank = unlimited
        m.set_customer_active(c, actor=admin, active=False)
        c.refresh_from_db()
        assert not c.is_active
        events = list(AuditEvent.objects.order_by("id").values_list("action", flat=True))
        assert events == ["customer.created", "customer.updated", "customer.deactivated"]
        updated = AuditEvent.objects.get(action="customer.updated")
        assert updated.before == {"phone": "0300", "credit_limit": "5000.00"}
        assert updated.after == {"phone": "0311", "credit_limit": "None"}


def test_customer_rules(farm: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        with pytest.raises(MasterError):
            m.create_customer(actor=admin, name=" ")
        with pytest.raises(MasterError):
            m.create_customer(actor=admin, name="X", credit_limit="-1.00")
        with pytest.raises(MasterError):
            m.create_customer(actor=admin, name="X", credit_limit="1.005")
        a = m.create_customer(actor=admin, name="Same Name")
        b = m.create_customer(actor=admin, name="Same Name")  # names are NOT unique (decision 4)
        assert a.pk != b.pk and m.has_duplicate_name("same name", exclude_pk=b.pk)
        with pytest.raises(MasterError):
            m.update_customer(a, actor=admin, is_walk_in=True)  # cannot be changed this way
        with pytest.raises(Exception):  # noqa: B017 - a stranger is refused
            m.create_customer(actor=None, name="Nobody")


def test_walk_in_is_unique_and_cannot_be_deactivated(farm: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        walk_in = Customer.objects.get(is_walk_in=True)
        with pytest.raises(MasterError):
            m.set_customer_active(walk_in, actor=admin, active=False)
        with pytest.raises(IntegrityError), transaction.atomic():
            Customer.objects.create(name="Second walk-in", is_walk_in=True)
        with pytest.raises(IntegrityError), transaction.atomic():  # the database refuses too
            Customer.objects.filter(pk=walk_in.pk).update(is_active=False)


def test_customer_balance_and_over_limit_come_from_the_ledger(farm: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    from apps.masters.selectors import annotated_balance, customers_with_balances, over_limit

    with farm_context(farm):
        c = m.create_customer(actor=admin, name="Owes", credit_limit="100.00")
        post_entry(
            date=DAY,
            memo="sale",
            lines=[
                LineSpec("1200", debit=D("150.00"), customer_id=c.pk),
                LineSpec("4000", credit=D("150.00")),
            ],
        )
        assert selectors.customer_balance(c.pk) == D("150.00")
        row = customers_with_balances().get(pk=c.pk)
        assert annotated_balance(row) == D("150.00") and over_limit(row, annotated_balance(row))
        unlimited = m.create_customer(actor=admin, name="Free")
        assert not over_limit(unlimited, D("999999.00"))  # never blocks, never flags


# --- items ------------------------------------------------------------------------------------


def test_items_and_categories(farm: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        eggs = ItemCategory.objects.get(name="Eggs")
        item = m.create_item(
            actor=admin, name="Jumbo", category=eggs, kind="egg", default_box_rate="4200.00"
        )
        assert item.default_box_rate == D("4200.00")
        with pytest.raises(MasterError):  # feed has no Box rate
            m.create_item(
                actor=admin, name="Pellets", category=eggs, kind="feed", default_box_rate="1.00"
            )
        with pytest.raises(IntegrityError), transaction.atomic():  # the database agrees
            Item.objects.filter(pk=Item.objects.get(name="Feed Bags").pk).update(
                default_box_rate=D("1.00")
            )
        m.set_item_active(item, actor=admin, active=False)
        item.refresh_from_db()
        assert not item.is_active  # deactivated, never deleted
        with pytest.raises(MasterError):
            m.update_item(item, actor=admin, kind="feed")


# --- financial accounts (FR-K2) ---------------------------------------------------------------


def test_farm_cash_is_unique_and_never_deactivates(farm: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        cash = FinancialAccount.objects.get(kind="farm_cash")
        with pytest.raises(CashError):
            cash_services.set_active(cash, actor=admin, active=False)
        with pytest.raises(IntegrityError), transaction.atomic():
            FinancialAccount.objects.create(name="Second cash", kind="farm_cash")
        with pytest.raises(IntegrityError), transaction.atomic():
            FinancialAccount.objects.filter(pk=cash.pk).update(is_active=False)


def test_a_bank_account_still_holding_money_cannot_be_deactivated(farm: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = cash_services.add_bank_account(actor=admin, name="HBL")
        post_entry(
            date=DAY,
            memo="opening",
            lines=[
                LineSpec("1020", debit=D("500.00"), financial_account_id=bank.pk),
                LineSpec("3900", credit=D("500.00")),
            ],
        )
        with pytest.raises(CashError):
            cash_services.set_active(bank, actor=admin, active=False)
        post_entry(
            date=DAY,
            memo="out",
            lines=[
                LineSpec("5000", debit=D("500.00")),
                LineSpec("1020", credit=D("500.00"), financial_account_id=bank.pk),
            ],
        )
        assert cash_services.set_active(bank, actor=admin, active=False).is_active is False


# --- ledger party rules (FR-T6) ---------------------------------------------------------------


def test_party_rules_in_the_ledger_service(farm: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        c = m.create_customer(actor=admin, name="C")
        cash = FinancialAccount.objects.get(kind="farm_cash")
        bank = cash_services.add_bank_account(actor=admin, name="Bank")
        bad: list[list[LineSpec]] = [
            [LineSpec("1200", debit=D("1.00")), LineSpec("4000", credit=D("1.00"))],  # no customer
            [
                LineSpec("5000", debit=D("1.00"), customer_id=c.pk),
                LineSpec("4000", credit=D("1.00")),
            ],
            [LineSpec("1010", debit=D("1.00")), LineSpec("4000", credit=D("1.00"))],  # no account
            [
                LineSpec("1010", debit=D("1.00"), financial_account_id=bank.pk),  # bank on 1010
                LineSpec("4000", credit=D("1.00")),
            ],
            [
                LineSpec("1020", debit=D("1.00"), financial_account_id=cash.pk),  # cash on 1020
                LineSpec("4000", credit=D("1.00")),
            ],
            [
                LineSpec("1200", debit=D("1.00"), customer_id=c.pk, financial_account_id=cash.pk),
                LineSpec("4000", credit=D("1.00")),
            ],
            [
                LineSpec("1200", debit=D("1.00"), customer_id=999999),
                LineSpec("4000", credit=D("1.00")),
            ],
        ]
        for lines in bad:
            with pytest.raises(LedgerError):
                post_entry(date=DAY, memo="bad", lines=lines)
        post_entry(
            date=DAY,
            memo="ok",
            lines=[
                LineSpec("1010", debit=D("1.00"), financial_account_id=cash.pk),
                LineSpec("1200", credit=D("1.00"), customer_id=c.pk),
            ],
        )


def test_a_line_cannot_point_at_another_farms_customer_or_account(farm: Farm, farm_b: Farm) -> None:
    with farm_context(farm_b):
        apply_starter_template()
        foreign_customer = Customer.objects.get(is_walk_in=True)
        foreign_cash = FinancialAccount.objects.get(kind="farm_cash")
    for field, value in (
        ("customer_id", foreign_customer.pk),
        ("financial_account_id", foreign_cash.pk),
    ):
        with pytest.raises(IntegrityError):
            with farm_context(farm):
                from apps.ledger.models import Account, JournalEntry

                entry = JournalEntry.objects.create(number=f"JE-RAW-{field}", date=DAY, memo="x")
                account = Account.objects.get(code="1200" if field == "customer_id" else "1010")
                JournalLine.objects.create(
                    entry=entry, account=account, debit=D("1.00"), **{field: value}
                )
                JournalLine.objects.create(
                    entry=entry, account=Account.objects.get(code="4000"), credit=D("1.00")
                )


def test_reversal_keeps_the_customer_and_account_of_each_line(farm: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    from apps.ledger.services import reverse_entry

    with farm_context(farm):
        c = m.create_customer(actor=admin, name="C")
        entry = post_entry(
            date=DAY,
            memo="sale",
            lines=[
                LineSpec("1200", debit=D("90.00"), customer_id=c.pk),
                LineSpec("4000", credit=D("90.00")),
            ],
        )
        reverse_entry(entry, reason="oops")
        assert selectors.customer_balance(c.pk) == D("0.00")


# --- the API ----------------------------------------------------------------------------------

A, B = "farm-a.localhost", "farm-b.localhost"


def signed_in(host: str, username: str) -> Client:
    client = Client()
    r = client.post(
        "/api/auth/login/",
        {"username": username, "password": "correct-horse-1"},
        content_type="application/json",
        HTTP_HOST=host,
    )
    assert r.status_code == 200
    return client


def send(client: Client, method: str, path: str, host: str, data: dict | None = None):  # type: ignore[no-untyped-def,type-arg]
    return getattr(client, method)(
        path, data or {}, content_type="application/json", HTTP_HOST=host
    )


def test_customers_api_round_trip(farm: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    client = signed_in(A, "adm")
    created = send(
        client, "post", "/api/masters/customers/", A, {"name": "Ali", "credit_limit": "250.00"}
    )
    assert created.status_code == 201 and created.json()["balance"] == "0.00"
    pk = created.json()["id"]
    assert send(client, "post", "/api/masters/customers/", A, {"name": "Ali"}).json()[
        "duplicate_name"
    ]
    assert (
        send(client, "patch", f"/api/masters/customers/{pk}/", A, {"phone": "0300"}).json()["phone"]
        == "0300"
    )
    names = [c["name"] for c in client.get("/api/masters/customers/", HTTP_HOST=A).json()]
    assert "Ali" in names and "Walk-in customer" in names
    assert (
        send(client, "post", f"/api/masters/customers/{pk}/deactivate/", A).json()["is_active"]
        is False
    )
    bad = send(client, "post", "/api/masters/customers/", A, {"name": ""})
    assert bad.status_code == 400


def test_walk_in_cannot_be_deactivated_through_the_api(farm: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    client = signed_in(A, "adm")
    walk_in = next(
        c for c in client.get("/api/masters/customers/", HTTP_HOST=A).json() if c["is_walk_in"]
    )
    r = send(client, "post", f"/api/masters/customers/{walk_in['id']}/deactivate/", A)
    assert r.status_code == 400


def test_other_farms_masters_answer_404_and_lists_are_separate(
    farm: Farm, farm_b: Farm, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm_b):
        apply_starter_template()
    make_member(farm_b, "boss-b", role="owner")
    a = signed_in(A, "adm")
    pk = send(a, "post", "/api/masters/customers/", A, {"name": "Only in A"}).json()["id"]
    b = signed_in(B, "boss-b")
    assert [c["name"] for c in b.get("/api/masters/customers/", HTTP_HOST=B).json()] == [
        "Walk-in customer"
    ]
    assert b.get(f"/api/masters/customers/{pk}/", HTTP_HOST=B).status_code == 404
    assert send(b, "patch", f"/api/masters/customers/{pk}/", B, {"phone": "x"}).status_code == 404
    assert send(b, "post", f"/api/masters/customers/{pk}/deactivate/", B).status_code == 404


def test_units_are_fixed_no_way_to_add_one(farm: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    client = signed_in(A, "adm")
    assert len(client.get("/api/masters/units/", HTTP_HOST=A).json()) == 4
    assert send(client, "post", "/api/masters/units/", A, {"code": "pallet"}).status_code == 405


def test_items_and_accounts_api(farm: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    client = signed_in(A, "adm")
    cats = {c["name"]: c["id"] for c in client.get("/api/masters/categories/", HTTP_HOST=A).json()}
    r = send(
        client,
        "post",
        "/api/masters/items/",
        A,
        {"name": "Jumbo", "category_id": cats["Eggs"], "kind": "egg", "default_box_rate": 4200.5},
    )
    assert r.status_code == 201 and r.json()["default_box_rate"] == "4200.50"
    assert (
        send(client, "post", f"/api/masters/items/{r.json()['id']}/deactivate/", A).json()[
            "is_active"
        ]
        is False
    )
    bank = send(client, "post", "/api/cash/accounts/", A, {"name": "Meezan"})
    assert bank.status_code == 201
    accounts = client.get("/api/cash/accounts/", HTTP_HOST=A).json()
    assert {a["kind"] for a in accounts} == {"farm_cash", "bank"}
    cash_id = next(a["id"] for a in accounts if a["kind"] == "farm_cash")
    assert send(client, "post", f"/api/cash/accounts/{cash_id}/deactivate/", A).status_code == 400


def test_masters_api_needs_a_signed_in_member(farm: Farm) -> None:
    assert Client().get("/api/masters/customers/", HTTP_HOST=A).status_code in (401, 403)
