"""Expense heads: own ledger account, starter set, template migration (FR-E1, FR-L1)."""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest

from apps.expenses import services
from apps.expenses.models import ExpenseHead
from apps.expenses.services import ExpenseError
from apps.expenses.starter import STARTER_HEADS
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template, apply_template_to_all_farms
from apps.ledger.models import Account
from apps.ledger.services import LedgerError, LineSpec, post_entry
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]


@pytest.fixture
def farm(farm_a: Farm) -> Farm:
    with farm_context(farm_a):
        apply_starter_template()
    return farm_a


@pytest.fixture
def admin(farm: Farm):  # type: ignore[no-untyped-def]
    return make_member(farm, "adm", role="admin")


def test_every_farm_gets_the_starter_heads_with_their_own_accounts(farm, farm_b: Farm) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm_b):
        apply_starter_template()
    for f in (farm, farm_b):
        with farm_context(f):
            heads = {h.name: h.account.code for h in ExpenseHead.objects.select_related("account")}
            assert set(heads) == set(STARTER_HEADS)
            assert heads["Feed"] == "5010" and heads["Medicine & Vaccines"] == "5020"
            assert sorted(heads.values()) == ["5010", "5020", "5030", "5040", "5050", "5060"]
            assert Account.objects.get(code="5010").name == "Feed"


def test_the_template_is_repeatable(farm) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        before = (ExpenseHead.objects.count(), Account.objects.count())
        apply_starter_template()
        assert (ExpenseHead.objects.count(), Account.objects.count()) == before


def test_the_data_migration_helper_repairs_an_existing_farm(farm, farm_b: Farm) -> None:  # type: ignore[no-untyped-def]
    """FR-L1: a later template change reaches farms created before it."""
    with farm_context(farm):
        ExpenseHead.objects.filter(name="Transport").delete()
        Account.objects.filter(code="5040").delete()
    assert apply_template_to_all_farms() >= 2
    assert apply_template_to_all_farms() >= 2  # twice is harmless
    with farm_context(farm):
        assert set(ExpenseHead.objects.values_list("name", flat=True)) == set(STARTER_HEADS)
    with farm_context(farm_b):  # a farm that had nothing is brought up too
        assert ExpenseHead.objects.count() == len(STARTER_HEADS)


def test_new_heads_take_the_next_free_code_in_that_farm(farm, farm_b: Farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        h = services.create_head(actor=admin, name="Packaging")
        assert h.account.code == "5070" and h.account.name == "Packaging"
    with farm_context(farm_b):  # independent numbering
        apply_starter_template()
        assert (
            services.create_head(
                actor=make_member(farm_b, "adm", role="admin"), name="Packaging"
            ).account.code
            == "5070"
        )


def test_head_name_rules(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        for bad in ("", "  ", "feed"):
            with pytest.raises(ExpenseError):
                services.create_head(actor=admin, name=bad)
        with pytest.raises(Exception):  # noqa: B017
            services.create_head(actor=None, name="X")


def test_an_inactive_head_cannot_be_posted_to_and_comes_back(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        head = ExpenseHead.objects.get(name="Utilities")
        services.set_head_active(head, actor=admin, active=False)
        lines = [
            LineSpec(head.account.code, debit=Decimal("1.00")),
            LineSpec("4900", credit=Decimal("1.00")),
        ]
        with pytest.raises(LedgerError):
            post_entry(date=datetime.date(2026, 11, 5), memo="x", lines=lines)
        services.set_head_active(head, actor=admin, active=True)
        post_entry(date=datetime.date(2026, 11, 5), memo="x", lines=lines)


def test_account_numbers_run_out_cleanly(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        for code in services.CODES:
            Account.objects.get_or_create(code=code, defaults={"name": f"x{code}"})
        with pytest.raises(ExpenseError):
            services.next_head_code()
