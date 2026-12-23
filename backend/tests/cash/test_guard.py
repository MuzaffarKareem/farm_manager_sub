"""Overdraft guard (rule 11): at approval and at reversal, from the document's own lines."""

from __future__ import annotations

import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.approvals import services as approvals
from apps.approvals.locking import LockTargets
from apps.approvals.services import Overdraft
from apps.cash import guard
from apps.cash import services as cash_services
from apps.cash.models import FinancialAccount
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.ledger import selectors
from apps.ledger.services import LedgerError, LineSpec, post_entry
from apps.masters import services as masters
from apps.partners import services as partner_services
from apps.payments import services as payments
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
def customer(farm: Farm, owner):  # type: ignore[no-untyped-def]
    with farm_context(farm):
        return masters.create_customer(actor=owner, name="Ali")


def cash() -> FinancialAccount:
    return FinancialAccount.objects.get(kind="farm_cash")


def received(owner, customer, account, amount: str):  # type: ignore[no-untyped-def]
    p = payments.create_payment(
        actor=owner,
        customer_id=customer.pk,
        financial_account_id=account.pk,
        amount=amount,
        doc_date=DAY,
    )
    return approvals.approve(p, actor=owner)


def fake_doc(*accounts: FinancialAccount):  # type: ignore[no-untyped-def]
    return SimpleNamespace(
        doc_type="TST",
        lock_targets=lambda: LockTargets(
            financial_accounts=[(FinancialAccount, [a.pk for a in accounts])]
        ),
    )


def test_reversing_a_payment_that_would_overdraw_cash_is_refused(farm, owner, customer) -> None:  # type: ignore[no-untyped-def]
    """The gap M3 left: the money was already spent, so taking the payment back must be refused."""
    with farm_context(farm):
        pay = received(owner, customer, cash(), "100.00")
        post_entry(
            date=DAY,
            memo="spent",
            lines=[cash().line(credit=D("80.00")), LineSpec("5000", debit=D("80.00"))],
        )
        with pytest.raises(Overdraft):
            approvals.reverse(pay, actor=owner, reason="bounced")
        pay.refresh_from_db()
        assert pay.status == "approved" and selectors.financial_account_balance(cash().pk) == D(
            "20.00"
        )
        post_entry(
            date=DAY,
            memo="put back",
            lines=[cash().line(debit=D("80.00")), LineSpec("4900", credit=D("80.00"))],
        )
        assert approvals.reverse(pay, actor=owner, reason="bounced").status == "reversed"


def test_the_same_rule_holds_for_a_bank_account(farm, owner, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        bank = cash_services.add_bank_account(actor=owner, name="HBL")
        pay = received(owner, customer, bank, "50.00")
        post_entry(
            date=DAY,
            memo="spent",
            lines=[bank.line(credit=D("50.00")), LineSpec("5000", debit=D("50.00"))],
        )
        with pytest.raises(Overdraft):
            approvals.reverse(pay, actor=owner, reason="x")


def test_custody_is_exempt_and_may_be_taken_back_into_the_negative(farm, owner, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        partner = partner_services.create_partner(actor=owner, name="A")
        custody = FinancialAccount.objects.get(partner=partner)
        pay = received(owner, customer, custody, "100.00")
        post_entry(
            date=DAY,
            memo="spent",
            lines=[custody.line(credit=D("100.00")), LineSpec("5000", debit=D("100.00"))],
        )
        approvals.reverse(pay, actor=owner, reason="x")  # custody goes to -100: allowed (rule 10)
        assert selectors.financial_account_balance(custody.pk) == D("-100.00")


def test_the_guard_only_looks_at_cash_that_goes_out(farm) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        lines = [cash().line(debit=D("999.00")), LineSpec("4900", credit=D("999.00"))]
        guard.check_posting(fake_doc(cash()), lines)  # money in never overdraws


def test_the_guard_refuses_posting_that_would_overdraw(farm) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        post_entry(
            date=DAY,
            memo="in",
            lines=[cash().line(debit=D("100.00")), LineSpec("4900", credit=D("100.00"))],
        )
        ok = [cash().line(credit=D("100.00")), LineSpec("5000", debit=D("100.00"))]
        guard.check_posting(fake_doc(cash()), ok)  # exactly everything is fine
        too_much = [cash().line(credit=D("100.01")), LineSpec("5000", debit=D("100.01"))]
        with pytest.raises(Overdraft) as err:
            guard.check_posting(fake_doc(cash()), too_much)
        assert "Farm Cash holds 100.00" in str(err.value)


def test_two_lines_on_one_account_are_netted(farm) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        lines = [
            cash().line(credit=D("30.00")),
            cash().line(debit=D("30.00")),
            LineSpec("5000", debit=D("30.00")),
            LineSpec("4900", credit=D("30.00")),
        ]
        guard.check_posting(fake_doc(cash()), lines)  # nets to nothing: no overdraft


def test_a_document_that_forgets_to_lock_its_account_fails_loudly(farm) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        lines = [cash().line(debit=D("1.00")), LineSpec("4900", credit=D("1.00"))]
        with pytest.raises(LedgerError, match="without locking"):
            guard.check_posting(fake_doc(), lines)


# --- account balances, statements, the sum rule (FR-K1) ----------------------------------------


def test_accounts_always_sum_to_the_control_accounts(farm, owner, customer) -> None:  # type: ignore[no-untyped-def]
    from apps.ledger.models import JournalLine

    with farm_context(farm):
        bank = cash_services.add_bank_account(actor=owner, name="HBL")
        partner = partner_services.create_partner(actor=owner, name="A")
        custody = FinancialAccount.objects.get(partner=partner)
        received(owner, customer, cash(), "100.00")
        received(owner, customer, bank, "40.00")
        received(owner, customer, custody, "25.00")
        post_entry(
            date=DAY,
            memo="spent",
            lines=[cash().line(credit=D("30.00")), LineSpec("5000", debit=D("30.00"))],
        )
        trial = dict(selectors.trial_balance(DAY))
        by_kind = {"farm_cash": D("0"), "bank": D("0"), "custody": D("0")}
        for a in FinancialAccount.objects.all():
            by_kind[a.kind] += selectors.financial_account_balance(a.pk)
        assert by_kind["farm_cash"] == trial["1010"] == D("70.00")
        assert by_kind["bank"] == trial["1020"] == D("40.00")
        assert by_kind["custody"] == trial["1300"] == D("25.00")
        assert not JournalLine.objects.filter(
            account__code__in=["1010", "1020", "1300"], financial_account__isnull=True
        ).exists()


def test_account_statement_runs_with_a_balance(farm, owner, customer) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        received(owner, customer, cash(), "100.00")
        post_entry(
            date=DAY + datetime.timedelta(days=1),
            memo="spent",
            lines=[cash().line(credit=D("30.00")), LineSpec("5000", debit=D("30.00"))],
        )
        s = selectors.financial_account_statement(cash().pk, None, None)
        assert [r["balance"] for r in s["rows"]] == ["100.00", "70.00"]  # type: ignore[attr-defined]
        assert s["closing"] == "70.00"
        assert (
            selectors.financial_account_statement(
                cash().pk, DAY + datetime.timedelta(days=1), None
            )["opening"]
            == "100.00"
        )


def test_custody_account_never_deactivates(farm, owner) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        partner = partner_services.create_partner(actor=owner, name="A")
        with pytest.raises(cash_services.CashError):
            cash_services.set_active(
                FinancialAccount.objects.get(partner=partner), actor=owner, active=False
            )


def test_account_api_shows_flags_and_statement_is_isolated(farm, farm_b: Farm, owner) -> None:  # type: ignore[no-untyped-def]
    from django.test import Client

    partner_pk = None
    with farm_context(farm):
        partner = partner_services.create_partner(actor=owner, name="A")
        custody = FinancialAccount.objects.get(partner=partner)
        post_entry(
            date=DAY,
            memo="spent for farm",
            lines=[custody.line(credit=D("10.00")), LineSpec("5000", debit=D("10.00"))],
        )
        partner_pk = custody.pk
    make_member(farm_b, "boss-b", role="owner")

    def login(host: str, user: str) -> Client:
        c = Client()
        c.post(
            "/api/auth/login/",
            {"username": user, "password": "correct-horse-1"},
            content_type="application/json",
            HTTP_HOST=host,
        )
        return c

    a = login("farm-a.localhost", "owner")
    rows = a.get("/api/cash/accounts/", HTTP_HOST="farm-a.localhost").json()
    c = next(r for r in rows if r["kind"] == "custody")
    assert c["balance"] == "-10.00" and c["negative"] is True and c["holds_cash"] is False
    st = a.get(f"/api/cash/accounts/{partner_pk}/statement/", HTTP_HOST="farm-a.localhost")
    assert st.status_code == 200 and st.json()["closing"] == "-10.00"
    b = login("farm-b.localhost", "boss-b")
    assert (
        b.get(
            f"/api/cash/accounts/{partner_pk}/statement/", HTTP_HOST="farm-b.localhost"
        ).status_code
        == 404
    )
