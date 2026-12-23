"""COB, TRF, ADJ, counts and settle custody (FR-K3..K6, FR-PT4): posting shapes, overdraft at
approval, simultaneous approvals, neutrality, append-only counts."""

from __future__ import annotations

import datetime
import threading
from decimal import Decimal

import psycopg
import pytest
from django.db import IntegrityError, ProgrammingError, connection, transaction
from django.test.utils import CaptureQueriesContext

from apps.approvals import services as approvals
from apps.approvals.models import Status
from apps.approvals.services import InvalidState, NotOwner, Overdraft
from apps.audit.models import AuditEvent
from apps.cash import services
from apps.cash.models import CashCount, FinancialAccount
from apps.cash.services import CashError
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.ledger import selectors
from apps.ledger.models import JournalLine
from apps.partners import services as partners
from apps.partners.services import PartnerError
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


def cash() -> FinancialAccount:
    return FinancialAccount.objects.get(kind="farm_cash")


def bal(account: FinancialAccount) -> Decimal:
    return selectors.financial_account_balance(account.pk)


def fund(owner, account, amount: str):  # type: ignore[no-untyped-def]
    cob = services.create_opening_balance(
        actor=owner, financial_account_id=account.pk, amount=amount, doc_date=DAY
    )
    return approvals.approve(cob, actor=owner)


def transfer(actor, src, dst, amount: str, day: datetime.date = DAY):  # type: ignore[no-untyped-def]
    return services.create_transfer(
        actor=actor, from_account_id=src.pk, to_account_id=dst.pk, amount=amount, doc_date=day
    )


def shape(entry) -> set[tuple[str, Decimal, Decimal]]:  # type: ignore[no-untyped-def]
    return {
        (ln.account.code, ln.debit, ln.credit)
        for ln in JournalLine.objects.filter(entry=entry).select_related("account")
    }


# --- opening balances (FR-K3) -------------------------------------------------------------------


def test_opening_balance_posts_account_against_opening_equity(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = services.add_bank_account(actor=admin, name="HBL")
        doc = services.create_opening_balance(
            actor=admin, financial_account_id=bank.pk, amount="1500.50", doc_date=DAY
        )
        assert doc.number == "COB-20261105-001" and bal(bank) == D("0.00")
        done = approvals.approve(doc, actor=owner)
        assert shape(done.journal_entry) == {
            ("1020", D("1500.50"), D("0.00")),
            ("3900", D("0.00"), D("1500.50")),
        }
        assert bal(bank) == D("1500.50")
        with pytest.raises(NotOwner):
            approvals.approve(
                services.create_opening_balance(
                    actor=admin, financial_account_id=bank.pk, amount="1.00", doc_date=DAY
                ),
                actor=admin,
            )


@pytest.mark.parametrize("bad", ["0.00", "-1.00", "1.005", "", "abc"])
def test_amounts_are_validated_for_every_cash_document(farm, admin, bad) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = services.add_bank_account(actor=admin, name="HBL")
        with pytest.raises(CashError):
            services.create_opening_balance(
                actor=admin, financial_account_id=bank.pk, amount=bad, doc_date=DAY
            )
        with pytest.raises(CashError):
            transfer(admin, cash(), bank, bad)
        with pytest.raises(CashError):
            services.create_adjustment(
                actor=admin,
                financial_account_id=cash().pk,
                direction="over",
                amount=bad,
                doc_date=DAY,
            )


def test_an_opening_balance_for_a_custody_account_is_allowed(farm, owner) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = partners.create_partner(actor=owner, name="A")
        c = FinancialAccount.objects.get(partner=p)
        done = fund(owner, c, "75.00")
        assert shape(done.journal_entry) == {
            ("1300", D("75.00"), D("0.00")),
            ("3900", D("0.00"), D("75.00")),
        }
        assert partners.balances(p.pk)["custody"] == D("75.00")


# --- transfers (FR-K4) --------------------------------------------------------------------------


def test_transfer_moves_money_and_posts_nothing_to_income_or_expense(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = services.add_bank_account(actor=admin, name="HBL")
        fund(owner, cash(), "500.00")
        before = dict(selectors.trial_balance(DAY))
        done = approvals.approve(transfer(admin, cash(), bank, "200.00"), actor=owner)
        assert done.number == "TRF-20261105-001"
        assert shape(done.journal_entry) == {
            ("1020", D("200.00"), D("0.00")),
            ("1010", D("0.00"), D("200.00")),
        }
        after = dict(selectors.trial_balance(DAY))
        assert (bal(cash()), bal(bank)) == (D("300.00"), D("200.00"))
        for code, value in after.items():  # only 1010 and 1020 moved; no 4xxx or 5xxx line
            if code not in ("1010", "1020"):
                assert value == before[code], code
        assert after["1010"] + after["1020"] == before["1010"] + before["1020"]  # nothing created


def test_transfer_rules(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = services.add_bank_account(actor=admin, name="HBL")
        with pytest.raises(CashError):
            transfer(admin, cash(), cash(), "1.00")  # the same account
        with pytest.raises(CashError):
            services.create_transfer(
                actor=admin, from_account_id=999999, to_account_id=bank.pk, amount="1", doc_date=DAY
            )
        services.set_active(bank, actor=admin, active=False)
        with pytest.raises(CashError):
            transfer(admin, cash(), bank, "1.00")  # inactive destination
        with pytest.raises(IntegrityError), transaction.atomic():  # and the database agrees
            from apps.cash.models import Transfer

            Transfer.objects.create(
                number="TRF-X",
                doc_date=DAY,
                from_account=cash(),
                to_account=cash(),
                amount=D("1.00"),
                created_by=admin,
            )


def test_a_transfer_cannot_overdraw_the_source_at_approval(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = services.add_bank_account(actor=admin, name="HBL")
        fund(owner, cash(), "100.00")
        too_much = transfer(admin, cash(), bank, "100.01")
        with pytest.raises(Overdraft):
            approvals.approve(too_much, actor=owner)
        too_much.refresh_from_db()
        assert (
            too_much.status == Status.PENDING and too_much.journal_entry_id is None
        )  # stays pending
        assert bal(cash()) == D("100.00")
        exact = approvals.approve(
            transfer(admin, cash(), bank, "100.00"), actor=owner
        )  # all of it is fine
        assert bal(cash()) == D("0.00") and exact.status == Status.APPROVED


def test_pending_transfers_do_not_count_only_approved_money_does(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = services.add_bank_account(actor=admin, name="HBL")
        pending = services.create_opening_balance(
            actor=admin, financial_account_id=cash().pk, amount="100.00", doc_date=DAY
        )
        with pytest.raises(Overdraft):
            approvals.approve(transfer(admin, cash(), bank, "50.00"), actor=owner)
        approvals.approve(pending, actor=owner)
        approvals.approve(transfer(admin, cash(), bank, "50.00"), actor=owner)


def test_reversing_a_transfer_needs_the_money_to_still_be_at_the_destination(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = services.add_bank_account(actor=admin, name="HBL")
        fund(owner, cash(), "100.00")
        trf = approvals.approve(transfer(admin, cash(), bank, "100.00"), actor=owner)
        onward = approvals.approve(
            transfer(admin, bank, cash(), "60.00"), actor=owner
        )  # 60 came back
        approvals.reverse(trf, actor=owner, reason="x") if False else None
        with pytest.raises(Overdraft):  # bank holds 40 but 100 would go back
            approvals.reverse(trf, actor=owner, reason="entered twice")
        approvals.reverse(onward, actor=owner, reason="undo")
        assert approvals.reverse(trf, actor=owner, reason="entered twice").status == Status.REVERSED
        assert (bal(cash()), bal(bank)) == (D("100.00"), D("0.00"))


def test_custody_can_be_the_source_and_goes_negative_but_not_cash(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = partners.create_partner(actor=admin, name="A")
        custody = FinancialAccount.objects.get(partner=p)
        approvals.approve(
            transfer(admin, custody, cash(), "80.00"), actor=owner
        )  # partner hands over
        assert bal(custody) == D("-80.00") and bal(cash()) == D("80.00")
        assert partners.balances(p.pk)["custody"] == D("-80.00")


def test_transfer_locks_both_accounts_in_id_order(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = services.add_bank_account(actor=admin, name="HBL")
        fund(owner, cash(), "100.00")
        for src, dst in ((cash(), bank), (bank, cash())):
            fund(owner, src, "10.00")
            trf = transfer(admin, src, dst, "5.00")
            with CaptureQueriesContext(connection) as ctx:
                approvals.approve(trf, actor=owner)
            account_locks = [
                q["sql"]
                for q in ctx.captured_queries
                if "FOR UPDATE" in q["sql"] and "cash_financialaccount" in q["sql"]
            ]
            assert account_locks, "accounts must be locked"
            ids = sorted([cash().pk, bank.pk])
            assert (
                f"IN ({ids[0]}, {ids[1]})" in account_locks[0]
            )  # one statement, ascending, both ids


def test_editing_a_pending_transfer_and_approved_is_final(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = services.add_bank_account(actor=admin, name="HBL")
        t = transfer(admin, cash(), bank, "10.00")
        approvals.edit_pending(t, actor=admin, amount="25.00", memo="fixed")
        t.refresh_from_db()
        assert t.amount == D("25.00")
        ev = AuditEvent.objects.get(action="document.edited")
        assert ev.before["amount"] == "10.00" and ev.after["amount"] == "25.00"
        with pytest.raises(CashError):  # an edit may not make both ends the same
            approvals.edit_pending(t, actor=admin, to_account=cash().pk)
        t.refresh_from_db()
        assert t.to_account_id == bank.pk
        fund(owner, cash(), "100.00")
        approvals.approve(t, actor=owner)
        with pytest.raises(InvalidState):
            approvals.edit_pending(t, actor=admin, amount="1.00")


# --- simultaneous approvals (rule 6 and 11) -----------------------------------------------------


def _run_approvals(farm, owner, docs):  # type: ignore[no-untyped-def]
    outcomes: list[str] = []
    barrier = threading.Barrier(len(docs))

    def worker(pk: int, model) -> None:  # type: ignore[no-untyped-def]
        try:
            with farm_context(farm):
                barrier.wait(timeout=20)
                approvals.approve(model.objects.get(pk=pk), actor=owner)
            outcomes.append("approved")
        except Overdraft:
            outcomes.append("overdraft")
        except BaseException as exc:  # noqa: BLE001
            outcomes.append(f"error: {exc!r}")
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(d.pk, type(d))) for d in docs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return outcomes


def test_simultaneous_transfers_cannot_spend_the_same_money(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = services.add_bank_account(actor=admin, name="HBL")
        fund(owner, cash(), "100.00")
        docs = [transfer(admin, cash(), bank, "40.00") for _ in range(5)]
    outcomes = _run_approvals(farm, owner, docs)
    assert sorted(outcomes) == ["approved", "approved", "overdraft", "overdraft", "overdraft"], (
        outcomes
    )
    with farm_context(farm):
        assert (bal(cash()), bal(bank)) == (D("20.00"), D("80.00"))


def test_opposite_transfers_at_the_same_time_do_not_deadlock(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = services.add_bank_account(actor=admin, name="HBL")
        fund(owner, cash(), "500.00")
        fund(owner, bank, "500.00")
        docs = []
        for i in range(8):
            src, dst = (cash(), bank) if i % 2 == 0 else (bank, cash())
            docs.append(transfer(admin, src, dst, "10.00"))
    outcomes = _run_approvals(farm, owner, docs)
    assert outcomes == ["approved"] * 8, outcomes
    with farm_context(farm):
        assert bal(cash()) + bal(bank) == D("1000.00")


# --- adjustments (FR-K6) ------------------------------------------------------------------------


def test_adjustment_over_and_short_post_against_cash_short_over(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, cash(), "100.00")
        over = approvals.approve(
            services.create_adjustment(
                actor=admin,
                financial_account_id=cash().pk,
                direction="over",
                amount="5.00",
                doc_date=DAY,
            ),
            actor=owner,
        )
        short = approvals.approve(
            services.create_adjustment(
                actor=admin,
                financial_account_id=cash().pk,
                direction="short",
                amount="12.00",
                doc_date=DAY,
            ),
            actor=owner,
        )
        assert shape(over.journal_entry) == {
            ("1010", D("5.00"), D("0.00")),
            ("5900", D("0.00"), D("5.00")),
        }
        assert shape(short.journal_entry) == {
            ("5900", D("12.00"), D("0.00")),
            ("1010", D("0.00"), D("12.00")),
        }
        assert bal(cash()) == D("93.00") and dict(selectors.trial_balance(DAY))["5900"] == D("7.00")


def test_a_short_adjustment_cannot_overdraw_and_rules(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, cash(), "10.00")
        short = services.create_adjustment(
            actor=admin,
            financial_account_id=cash().pk,
            direction="short",
            amount="10.01",
            doc_date=DAY,
        )
        with pytest.raises(Overdraft):
            approvals.approve(short, actor=owner)
        for kwargs in ({"direction": "sideways"}, {"direction": ""}):
            with pytest.raises(CashError):
                services.create_adjustment(
                    actor=admin, financial_account_id=cash().pk, amount="1", doc_date=DAY, **kwargs
                )
        p = partners.create_partner(actor=admin, name="A")
        with pytest.raises(CashError):  # custody is not counted or adjusted
            services.create_adjustment(
                actor=admin,
                financial_account_id=FinancialAccount.objects.get(partner=p).pk,
                direction="over",
                amount="1",
                doc_date=DAY,
            )
        with pytest.raises(CashError):
            services.create_adjustment(
                actor=admin,
                financial_account_id=cash().pk,
                direction="over",
                amount="1",
                doc_date=DAY,
                count_id=999999,
            )


# --- cash counts (FR-K5) ------------------------------------------------------------------------


def test_a_count_compares_notes_and_coins_with_the_books_and_posts_nothing(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, cash(), "12000.00")
        trial = selectors.trial_balance(DAY)
        count = services.create_count(
            actor=admin,
            financial_account_id=cash().pk,
            count_date=DAY,
            notes={"5000": 2, "1000": "1", "500": 0, "10": 3},
            coins="45.50",
            memo="evening",
        )
        assert count.counted_total == D("11075.50")  # 10000 + 1000 + 30 + 45.50
        assert (count.books_total, count.difference) == (D("12000.00"), D("-924.50"))
        assert {ln.denomination: ln.quantity for ln in count.lines.all()} == {
            5000: 2,
            1000: 1,
            10: 3,
        }
        assert selectors.trial_balance(DAY) == trial  # nothing was posted
        assert AuditEvent.objects.filter(action="cash_count.created").count() == 1
        link = services.create_adjustment(
            actor=admin,
            financial_account_id=cash().pk,
            direction="short",
            amount="924.50",
            doc_date=DAY,
            count_id=count.pk,
        )
        assert link.count_id == count.pk


@pytest.mark.parametrize(
    "notes",
    [{"7": 1}, {"abc": 1}, {"5000": -1}, {"5000": "1.5"}, {"5000": "x"}, "nope"],
)
def test_count_input_is_validated(farm, admin, notes) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm), pytest.raises(CashError):
        services.create_count(
            actor=admin, financial_account_id=cash().pk, count_date=DAY, notes=notes
        )


def test_only_farm_cash_is_counted_and_coins_cannot_be_negative(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = services.add_bank_account(actor=admin, name="HBL")
        with pytest.raises(CashError):
            services.create_count(
                actor=admin, financial_account_id=bank.pk, count_date=DAY, notes={}
            )
        with pytest.raises(CashError):
            services.create_count(
                actor=admin, financial_account_id=cash().pk, count_date=DAY, notes={}, coins="-1"
            )
        empty = services.create_count(
            actor=admin, financial_account_id=cash().pk, count_date=DAY, notes={}
        )
        assert empty.counted_total == D("0.00") and empty.difference == D("0.00")


def test_counts_can_never_be_changed_or_removed(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        count = services.create_count(
            actor=admin, financial_account_id=cash().pk, count_date=DAY, notes={"100": 1}
        )
    for sql in (
        "UPDATE cash_cashcount SET memo = 'x' WHERE id = %s",
        "DELETE FROM cash_cashcount WHERE id = %s",
        "UPDATE cash_cashcountline SET quantity = 9 WHERE count_id = %s",
        "DELETE FROM cash_cashcountline WHERE count_id = %s",
    ):
        with (
            pytest.raises((IntegrityError, ProgrammingError)),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                sql, [count.pk]
            )  # no privilege (and a trigger backs it up for the owner)
    with farm_context(farm):
        assert CashCount.objects.get(pk=count.pk).memo == ""


def test_the_app_login_has_no_update_or_delete_right_on_counts(
    farm, admin, as_app_login: psycopg.Connection
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        services.create_count(
            actor=admin, financial_account_id=cash().pk, count_date=DAY, notes={"100": 1}
        )
    for table in ("cash_cashcount", "cash_cashcountline"):
        with as_app_login.transaction():
            as_app_login.execute("SELECT set_config('app.farm_id', %s, true)", [str(farm.pk)])
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                as_app_login.execute(f"DELETE FROM {table}")


# --- settle custody (FR-PT4) --------------------------------------------------------------------


def test_settle_custody_pays_the_negative_balance_from_cash(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = partners.create_partner(actor=admin, name="A")
        custody = FinancialAccount.objects.get(partner=p)
        with pytest.raises(PartnerError):  # nothing owed yet
            partners.settle_custody(actor=admin, partner=p, from_account_id=cash().pk, doc_date=DAY)
        approvals.approve(transfer(admin, custody, cash(), "300.00"), actor=owner)  # custody -300
        fund(owner, cash(), "1000.00")
        trf = partners.settle_custody(
            actor=admin, partner=p, from_account_id=cash().pk, doc_date=DAY
        )
        assert (trf.amount, trf.to_account_id, trf.status) == (
            D("300.00"),
            custody.pk,
            Status.PENDING,
        )
        approvals.approve(trf, actor=owner)
        assert partners.balances(p.pk)["custody"] == D("0.00") and bal(cash()) == D("1000.00")
        with pytest.raises(PartnerError):  # settled: nothing left
            partners.settle_custody(actor=admin, partner=p, from_account_id=cash().pk, doc_date=DAY)


def test_settle_custody_still_obeys_the_overdraft_rule(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = partners.create_partner(actor=admin, name="A")
        custody = FinancialAccount.objects.get(partner=p)
        approvals.approve(transfer(admin, custody, cash(), "50.00"), actor=owner)
        approvals.approve(
            services.create_adjustment(
                actor=admin,
                financial_account_id=cash().pk,
                direction="short",
                amount="40.00",
                doc_date=DAY,
            ),
            actor=owner,
        )
        trf = partners.settle_custody(
            actor=admin, partner=p, from_account_id=cash().pk, doc_date=DAY
        )  # 50 owed, 10 held
        with pytest.raises(Overdraft):
            approvals.approve(trf, actor=owner)
        with pytest.raises(PartnerError):  # the source must be cash or a bank
            partners.settle_custody(
                actor=admin, partner=p, from_account_id=custody.pk, doc_date=DAY
            )
