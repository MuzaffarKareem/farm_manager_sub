"""Ledger rules 2-4 and 21, FR-T6, run as a restricted login (SRS 22.2, 22.3)."""

from __future__ import annotations

import datetime
from decimal import Decimal

import psycopg
import pytest
from django.db import IntegrityError, connection, transaction

from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.ledger import selectors
from apps.ledger.models import Account, JournalEntry, JournalLine
from apps.ledger.services import LedgerError, LineSpec, post_entry, reverse_entry
from apps.ledger.starter import apply_starter_chart

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]

DAY = datetime.date(2026, 11, 5)


def D(value: str) -> Decimal:
    return Decimal(value)


@pytest.fixture
def chart_a(farm_a: Farm) -> Farm:
    with farm_context(farm_a):
        apply_starter_chart()
    return farm_a


@pytest.fixture
def chart_b(farm_b: Farm) -> Farm:
    with farm_context(farm_b):
        apply_starter_chart()
    return farm_b


def sale(amount: str = "100.00") -> list[LineSpec]:
    return [
        LineSpec("5000", debit=D(amount)),
        LineSpec("4000", credit=D(amount)),
    ]


def test_starter_chart_has_the_srs_accounts_and_is_idempotent(chart_a: Farm) -> None:
    with farm_context(chart_a):
        apply_starter_chart()  # second run adds nothing
        codes = set(Account.objects.values_list("code", flat=True))
        assert {"1010", "1020", "1200", "1300", "2100", "2200", "3100", "3200", "3900"} <= codes
        assert {"4000", "4010", "4100", "4200", "4900", "5000", "5800", "5900"} <= codes
        assert Account.objects.filter(code="1010").count() == 1


def test_posting_a_balanced_entry_numbers_it_per_farm(chart_a: Farm, chart_b: Farm) -> None:
    with farm_context(chart_a):
        entry = post_entry(date=DAY, memo="sale", lines=sale())
    with farm_context(chart_b):
        entry_b = post_entry(date=DAY, memo="sale", lines=sale())
    assert entry.number == entry_b.number == "JE-20261105-001"


def test_unbalanced_entry_is_refused_in_code(chart_a: Farm) -> None:
    with farm_context(chart_a), pytest.raises(LedgerError):
        post_entry(
            date=DAY,
            memo="x",
            lines=[LineSpec("5000", debit=D("100.00")), LineSpec("4000", credit=D("99.99"))],
        )


def test_unbalanced_entry_is_refused_by_the_database_at_commit(chart_a: Farm) -> None:
    """Bypass the service: the deferred constraint trigger is the second guard (rule 3)."""
    with farm_context(chart_a):
        accounts = {a.code: a for a in Account.objects.all()}
    with pytest.raises(IntegrityError):
        with farm_context(chart_a):
            entry = JournalEntry.objects.create(number="JE-RAW-1", date=DAY, memo="raw")
            JournalLine.objects.create(entry=entry, account=accounts["5000"], debit=D("10.00"))
            JournalLine.objects.create(entry=entry, account=accounts["4000"], credit=D("9.00"))


def test_entry_without_lines_is_refused_by_the_database(chart_a: Farm) -> None:
    with pytest.raises(IntegrityError):
        with farm_context(chart_a):
            JournalEntry.objects.create(number="JE-RAW-2", date=DAY, memo="empty")


def test_line_must_have_exactly_one_positive_side(chart_a: Farm) -> None:
    with farm_context(chart_a):
        for debit, credit in [("0.00", "0.00"), ("5.00", "5.00"), ("-5.00", "0.00")]:
            with pytest.raises(LedgerError):
                post_entry(
                    date=DAY,
                    memo="bad",
                    lines=[
                        LineSpec("5000", debit=D(debit), credit=D(credit)),
                        LineSpec("4000", credit=D("5.00")),
                    ],
                )


def test_unknown_or_inactive_account_is_refused(chart_a: Farm) -> None:
    with farm_context(chart_a):
        with pytest.raises(LedgerError):
            post_entry(
                date=DAY,
                memo="x",
                lines=[LineSpec("9999", debit=D("1")), LineSpec("4000", credit=D("1"))],
            )
        Account.objects.filter(code="4900").update(is_active=False)
        with pytest.raises(LedgerError):
            post_entry(
                date=DAY,
                memo="x",
                lines=[LineSpec("5000", debit=D("1")), LineSpec("4900", credit=D("1"))],
            )


def test_journal_rows_cannot_be_updated_or_deleted_even_by_the_owner(
    chart_a: Farm, superuser_conn: psycopg.Connection
) -> None:
    with farm_context(chart_a):
        entry = post_entry(date=DAY, memo="sale", lines=sale())
    # As the restricted login: privilege error (grants revoked).
    for table in ("ledger_journalentry", "ledger_journalline"):
        for statement in (f"UPDATE {table} SET farm_id = farm_id", f"DELETE FROM {table}"):
            with pytest.raises(Exception) as err:  # noqa: B017
                with transaction.atomic(), farm_context(chart_a), connection.cursor() as cursor:
                    cursor.execute(statement)
            assert "denied" in str(err.value) or "append-only" in str(err.value)
    # Even a superuser is stopped by the trigger.
    db = superuser_conn
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        with db.transaction():
            db.execute("UPDATE ledger_journalline SET debit = debit")
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        with db.transaction():
            db.execute("DELETE FROM ledger_journalentry WHERE id = %s", [entry.pk])


def test_reversal_posts_the_mirror_entry_once_only(chart_a: Farm) -> None:
    with farm_context(chart_a):
        entry = post_entry(date=DAY, memo="sale", lines=sale("250.00"))
        reversal = reverse_entry(entry, reason="customer error", date=DAY)
        assert reversal.reverses_id == entry.pk
        mirrored = {(ln.account.code, ln.debit, ln.credit) for ln in reversal.lines.all()}
        assert mirrored == {("5000", D("0"), D("250.00")), ("4000", D("250.00"), D("0"))}
        assert dict(selectors.trial_balance(DAY))["5000"] == D("0.00")
        with pytest.raises(LedgerError):
            reverse_entry(entry, reason="again")  # reversed once
        with pytest.raises(LedgerError):
            reverse_entry(reversal, reason="undo the undo")  # a reversal cannot be reversed


def test_reversal_needs_a_reason(chart_a: Farm) -> None:
    with farm_context(chart_a):
        entry = post_entry(date=DAY, memo="sale", lines=sale())
        with pytest.raises(LedgerError):
            reverse_entry(entry, reason="  ")


def test_database_refuses_a_second_reversal_and_reversing_a_reversal(chart_a: Farm) -> None:
    with farm_context(chart_a):
        entry = post_entry(date=DAY, memo="sale", lines=sale())
        reversal = reverse_entry(entry, reason="r")
        accounts = {a.code: a for a in Account.objects.all()}

    def raw(reverses: JournalEntry, number: str) -> None:
        e = JournalEntry.objects.create(number=number, date=DAY, memo="raw", reverses=reverses)
        JournalLine.objects.create(entry=e, account=accounts["5000"], credit=D("1.00"))
        JournalLine.objects.create(entry=e, account=accounts["4000"], debit=D("1.00"))

    with pytest.raises(IntegrityError), farm_context(chart_a):
        raw(entry, "JE-RAW-3")  # second reversal of the same entry
    with pytest.raises(IntegrityError), farm_context(chart_a):
        raw(reversal, "JE-RAW-4")  # reversal of a reversal


def test_a_line_cannot_point_at_another_farms_account(chart_a: Farm, chart_b: Farm) -> None:
    """FR-T6: composite foreign keys keep every journal line inside one farm."""
    with farm_context(chart_b):
        foreign_account = Account.objects.get(code="4000")
    with pytest.raises(IntegrityError):
        with farm_context(chart_a):
            entry = JournalEntry.objects.create(number="JE-RAW-5", date=DAY, memo="x")
            JournalLine.objects.create(entry=entry, account_id=foreign_account.pk, debit=D("1.00"))
            JournalLine.objects.create(entry=entry, account_id=foreign_account.pk, credit=D("1.00"))


def test_a_line_cannot_point_at_another_farms_entry(chart_a: Farm, chart_b: Farm) -> None:
    with farm_context(chart_b):
        entry_b = post_entry(date=DAY, memo="b", lines=sale())
    with farm_context(chart_a):
        account = Account.objects.get(code="5000")
    with pytest.raises(IntegrityError):
        with farm_context(chart_a):
            JournalLine.objects.create(entry_id=entry_b.pk, account=account, debit=D("1.00"))


def test_trial_balance_is_per_farm_and_balances(chart_a: Farm, chart_b: Farm) -> None:
    with farm_context(chart_a):
        post_entry(date=DAY, memo="s", lines=sale("100.00"))
        post_entry(date=DAY, memo="s2", lines=sale("50.50"))
    with farm_context(chart_b):
        post_entry(date=DAY, memo="s", lines=sale("7.00"))
    with farm_context(chart_a):
        rows = dict(selectors.trial_balance(DAY))
        assert rows["5000"] == D("150.50")
        assert rows["4000"] == D("-150.50")
        assert sum(rows.values()) == D("0.00")
    with farm_context(chart_b):
        assert dict(selectors.trial_balance(DAY))["5000"] == D("7.00")


def test_trial_balance_respects_the_as_of_date(chart_a: Farm) -> None:
    with farm_context(chart_a):
        post_entry(date=DAY, memo="early", lines=sale("10.00"))
        post_entry(date=DAY + datetime.timedelta(days=3), memo="late", lines=sale("5.00"))
        assert dict(selectors.trial_balance(DAY))["5000"] == D("10.00")
        assert dict(selectors.trial_balance(DAY + datetime.timedelta(days=3)))["5000"] == D("15.00")


def test_only_the_ledger_app_writes_journal_rows() -> None:
    """Rule 2: grep the code base: nothing outside apps/ledger creates journal rows."""
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2] / "apps"
    pattern = re.compile(
        r"(JournalEntry|JournalLine)\.(objects|all_farms)\.(create|bulk_create|update)|"
        r"(JournalEntry|JournalLine)\("
    )
    offenders = [
        str(p.relative_to(root))
        for p in root.rglob("*.py")
        if "ledger" not in p.parts
        and "migrations" not in p.parts
        and pattern.search(p.read_text("utf-8"))
    ]
    assert offenders == []
