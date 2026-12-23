"""Counts are append-only even for the table owner (a trigger, not just a revoked grant)."""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction

from apps.cash.models import CashCount, CashCountLine, FinancialAccount
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from tests.conftest import make_member

pytestmark = pytest.mark.django_db(transaction=True)


def test_the_owner_cannot_update_or_delete_a_count_or_its_lines(farm_a: Farm) -> None:
    person = make_member(farm_a, "adm", role="admin")
    with farm_context(farm_a):
        apply_starter_template()
        count = CashCount.objects.create(
            financial_account=FinancialAccount.objects.get(kind="farm_cash"),
            count_date=datetime.date(2026, 11, 5),
            counted_total=Decimal("100.00"),
            books_total=Decimal("100.00"),
            difference=Decimal("0.00"),
            created_by=person,
        )
        CashCountLine.objects.create(count=count, denomination=100, quantity=1)
    for sql in (
        "UPDATE cash_cashcount SET memo = 'x' WHERE id = %s",
        "DELETE FROM cash_cashcount WHERE id = %s",
        "UPDATE cash_cashcountline SET quantity = 2 WHERE count_id = %s",
        "DELETE FROM cash_cashcountline WHERE count_id = %s",
    ):
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql, [count.pk])


def test_a_count_whose_difference_is_not_counted_minus_books_is_refused(farm_a: Farm) -> None:
    person = make_member(farm_a, "adm", role="admin")
    with farm_context(farm_a):
        apply_starter_template()
        with pytest.raises(IntegrityError), transaction.atomic():
            CashCount.objects.create(
                financial_account=FinancialAccount.objects.get(kind="farm_cash"),
                count_date=datetime.date(2026, 11, 5),
                counted_total=Decimal("100.00"),
                books_total=Decimal("90.00"),
                difference=Decimal("5.00"),
                created_by=person,
            )
