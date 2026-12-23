"""PRF, WDR, balances, flags, statements, shares and the suggested split (FR-PT2..PT7)."""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction
from hypothesis import given, settings
from hypothesis import strategies as st

from apps.approvals import services as approvals
from apps.approvals.models import Status
from apps.approvals.services import NotOwner, Overdraft
from apps.cash import services as cash_services
from apps.cash.models import FinancialAccount
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.ledger import selectors
from apps.ledger.models import JournalLine
from apps.partners import services
from apps.partners.models import ProfitAllocationLine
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


def fund(owner, account, amount: str) -> None:  # type: ignore[no-untyped-def]
    doc = cash_services.create_opening_balance(
        actor=owner, financial_account_id=account.pk, amount=amount, doc_date=DAY
    )
    approvals.approve(doc, actor=owner)


def shape(doc):  # type: ignore[no-untyped-def]
    return {
        (ln.account.code, ln.debit, ln.credit, ln.partner_id)
        for ln in JournalLine.objects.filter(entry=doc.journal_entry).select_related("account")
    }


def two(admin):  # type: ignore[no-untyped-def]
    return (
        services.create_partner(actor=admin, name="Amir"),
        services.create_partner(actor=admin, name="Bilal"),
    )


# --- profit allocation --------------------------------------------------------------------------


def test_allocation_posts_clearing_against_each_partner_and_moves_no_cash(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        a, b = two(admin)
        fund(owner, cash(), "100.00")
        before = selectors.financial_account_balance(cash().pk)
        doc = services.create_allocation(
            actor=owner,
            doc_date=DAY,
            memo="Q3",
            lines=[
                {"partner_id": a.pk, "amount": "600.00"},
                {"partner_id": b.pk, "amount": "400.01"},
            ],
        )
        assert doc.number == "PRF-20261105-001" and doc.total == D("1000.01")
        assert doc.describe() == "Profit 1,000.01: Amir 600.00, Bilal 400.01"
        done = approvals.approve(doc, actor=owner)
        assert shape(done) == {
            ("3200", D("1000.01"), D("0.00"), None),
            ("3100", D("0.00"), D("600.00"), a.pk),
            ("3100", D("0.00"), D("400.01"), b.pk),
        }
        assert selectors.financial_account_balance(cash().pk) == before  # no cash moved
        assert services.balances(a.pk)["profit"] == D("600.00")
        trial = dict(selectors.trial_balance(DAY))
        assert trial["3200"] == D("1000.01") and all(
            v == D("0.00") for k, v in trial.items() if k[0] in "45"
        )


def test_allocation_is_owner_only_to_create_edit_and_approve(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        a, _ = two(admin)
        with pytest.raises(NotOwner):
            services.create_allocation(
                actor=admin, doc_date=DAY, lines=[{"partner_id": a.pk, "amount": "1"}]
            )
        doc = services.create_allocation(
            actor=owner, doc_date=DAY, lines=[{"partner_id": a.pk, "amount": "5.00"}]
        )
        with pytest.raises(NotOwner):
            approvals.edit_pending(doc, actor=admin, memo="x")
        with pytest.raises(NotOwner):
            approvals.approve(doc, actor=admin)
        approvals.edit_pending(
            doc, actor=owner, memo="ok", lines=[{"partner_id": a.pk, "amount": "7.50"}]
        )
        assert services.ProfitAllocation.objects.get(pk=doc.pk).total == D("7.50")


@pytest.mark.parametrize(
    "lines",
    [[], None, "x", [{"partner_id": 999999, "amount": "1"}], [{"amount": "1"}], ["no"]],
)
def test_allocation_lines_are_validated(farm, owner, admin, lines) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm), pytest.raises(PartnerError):
        two(admin)
        services.create_allocation(actor=owner, doc_date=DAY, lines=lines)


def test_allocation_amounts_duplicates_and_inactive(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        a, b = two(admin)
        for bad in ("0", "-1", "1.001", "x", ""):
            with pytest.raises(PartnerError):
                services.create_allocation(
                    actor=owner, doc_date=DAY, lines=[{"partner_id": a.pk, "amount": bad}]
                )
        with pytest.raises(PartnerError):
            services.create_allocation(
                actor=owner,
                doc_date=DAY,
                lines=[{"partner_id": a.pk, "amount": "1"}, {"partner_id": a.pk, "amount": "2"}],
            )
        services.set_active(b, actor=owner, active=False)
        with pytest.raises(PartnerError):
            services.create_allocation(
                actor=owner, doc_date=DAY, lines=[{"partner_id": b.pk, "amount": "1"}]
            )
        with (
            pytest.raises(IntegrityError),
            transaction.atomic(),
        ):  # database: amount must be positive
            doc = services.create_allocation(
                actor=owner, doc_date=DAY, lines=[{"partner_id": a.pk, "amount": "1"}]
            )
            ProfitAllocationLine.objects.create(allocation=doc, partner=a, amount=D("0.00"))


def test_reversing_an_allocation_restores_the_balances(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        a, _ = two(admin)
        done = approvals.approve(
            services.create_allocation(
                actor=owner, doc_date=DAY, lines=[{"partner_id": a.pk, "amount": "50.00"}]
            ),
            actor=owner,
        )
        approvals.reverse(done, actor=owner, reason="wrong quarter")
        assert services.balances(a.pk)["profit"] == D("0.00") and done.status != Status.PENDING


# --- withdrawals --------------------------------------------------------------------------------


def withdraw(actor, partner, account, amount: str):  # type: ignore[no-untyped-def]
    return services.create_withdrawal(
        actor=actor,
        partner_id=partner.pk,
        financial_account_id=account.pk,
        amount=amount,
        doc_date=DAY,
    )


def test_withdrawal_from_cash_is_drawings_not_an_expense(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        a, _ = two(admin)
        fund(owner, cash(), "500.00")
        before = dict(selectors.trial_balance(DAY))
        done = approvals.approve(withdraw(admin, a, cash(), "120.00"), actor=owner)
        assert (
            done.number == "WDR-20261105-001" and done.describe() == "Amir: 120.00 from Farm Cash"
        )
        assert shape(done) == {
            ("3100", D("120.00"), D("0.00"), a.pk),
            ("1010", D("0.00"), D("120.00"), None),
        }
        after = dict(selectors.trial_balance(DAY))
        assert all(after[k] == before[k] for k in after if k[0] in "45")  # profit unchanged
        assert services.balances(a.pk)["profit"] == D("-120.00")  # drawings: negative, allowed
        assert services.flags(a.pk) == {
            "custody_negative": False,
            "payable_negative": False,
            "profit_negative": True,
        }


def test_withdrawal_from_own_custody_names_the_partner_on_both_lines(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        a, b = two(admin)
        mine = FinancialAccount.objects.get(partner=a)
        theirs = FinancialAccount.objects.get(partner=b)
        fund(owner, mine, "40.00")
        done = approvals.approve(withdraw(admin, a, mine, "40.00"), actor=owner)
        assert shape(done) == {
            ("3100", D("40.00"), D("0.00"), a.pk),
            ("1300", D("0.00"), D("40.00"), a.pk),
        }
        with pytest.raises(PartnerError):  # not another partner's custody
            withdraw(admin, a, theirs, "1.00")


def test_withdrawal_cannot_overdraw_cash_and_validates(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        a, _ = two(admin)
        fund(owner, cash(), "10.00")
        doc = withdraw(admin, a, cash(), "10.01")
        with pytest.raises(Overdraft):
            approvals.approve(doc, actor=owner)
        doc.refresh_from_db()
        assert doc.status == Status.PENDING
        for bad in ("0", "-3", "abc"):
            with pytest.raises(PartnerError):
                withdraw(admin, a, cash(), bad)
        with pytest.raises(PartnerError):
            services.create_withdrawal(
                actor=admin, partner_id=a.pk, financial_account_id=99999, amount="1", doc_date=DAY
            )
        # editing keeps the pairing rule
        ok = withdraw(admin, a, cash(), "1.00")
        other = FinancialAccount.objects.get(partner=services.Partner.objects.get(name="Bilal"))
        with pytest.raises(PartnerError):
            approvals.edit_pending(ok, actor=admin, financial_account=other.pk)


# --- balances, flags and statements -------------------------------------------------------------


def test_three_balances_stay_apart_with_flags_and_statements(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    from apps.expenses import services as exp
    from apps.expenses.models import ExpenseHead

    with farm_context(farm):
        a, _ = two(admin)
        custody = FinancialAccount.objects.get(partner=a)
        fund(owner, cash(), "1000.00")
        head = ExpenseHead.objects.get(name="Feed")
        approvals.approve(
            exp.create_expense(
                actor=admin, head_id=head.pk, amount="30.00", doc_date=DAY, paid_by_partner_id=a.pk
            ),
            actor=owner,
        )
        approvals.approve(
            exp.create_expense(
                actor=admin,
                head_id=head.pk,
                amount="25.00",
                doc_date=DAY,
                financial_account_id=custody.pk,
            ),
            actor=owner,
        )
        approvals.approve(
            services.create_allocation(
                actor=owner, doc_date=DAY, lines=[{"partner_id": a.pk, "amount": "200.00"}]
            ),
            actor=owner,
        )
        approvals.approve(withdraw(admin, a, cash(), "50.00"), actor=owner)
        assert services.balances(a.pk) == {
            "custody": D("-25.00"),
            "payable": D("30.00"),
            "profit": D("150.00"),
        }
        assert services.flags(a.pk) == {
            "custody_negative": True,
            "payable_negative": False,
            "profit_negative": False,
        }
        st_ = selectors.partner_statement(a.pk, "profit", None, None)
        rows = list(st_["rows"])  # type: ignore[call-overload]
        assert [r["balance"] for r in rows] == ["200.00", "150.00"] and st_["closing"] == "150.00"
        pay = selectors.partner_statement(a.pk, "payable", None, None)
        assert pay["closing"] == "30.00"
        assert selectors.partner_statement(a.pk, "custody", None, None)["closing"] == "-25.00"


def test_a_partner_with_a_balance_cannot_be_deactivated(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        a, _ = two(admin)
        approvals.approve(
            services.create_allocation(
                actor=owner, doc_date=DAY, lines=[{"partner_id": a.pk, "amount": "1.00"}]
            ),
            actor=owner,
        )
        with pytest.raises(PartnerError):
            services.set_active(a, actor=owner, active=False)


# --- shares and the suggested split -------------------------------------------------------------


def test_suggested_split_adds_up_exactly_with_largest_remainder(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        a, b = two(admin)
        c = services.create_partner(actor=admin, name="Carim")
        services.set_shares(
            actor=owner, effective_from=DAY, percents={a.pk: "33.33", b.pk: "33.33", c.pk: "33.34"}
        )
        rows = services.suggest_split("100.00", DAY)
        assert [r["amount"] for r in rows] == ["33.33", "33.33", "33.34"]
        rows = services.suggest_split("0.01", DAY)  # one cent: goes to the biggest remainder
        assert sorted(r["amount"] for r in rows) == ["0.00", "0.00", "0.01"]
        assert sum(D(r["amount"]) for r in services.suggest_split("1000.01", DAY)) == D("1000.01")
        with pytest.raises(PartnerError):
            services.suggest_split("100", DAY - datetime.timedelta(days=1))  # no schedule yet
        with pytest.raises(PartnerError):
            services.suggest_split("0", DAY)


@settings(max_examples=200, deadline=None)
@given(
    cents=st.integers(min_value=0, max_value=10**10),
    weights=st.lists(st.integers(min_value=0, max_value=100000), min_size=1, max_size=8).filter(
        lambda w: sum(w) > 0
    ),
)
def test_split_cents_always_adds_up_and_stays_close_to_the_share(cents, weights) -> None:  # type: ignore[no-untyped-def]
    """Property: for any shares totalling 100 the parts sum to the cents, and each part is
    within one cent of its exact share."""
    total = sum(weights)
    pct = [D(w * 10000 // total) / D(100) for w in weights]
    pct[0] += D("100.00") - sum(pct)  # exactly 100.00
    shares = dict(enumerate(pct))
    parts = services.split_cents(cents, shares)
    assert sum(parts.values()) == cents
    for i, p in shares.items():
        assert abs(D(parts[i]) - D(cents) * p / 100) < 1


def test_shares_keep_history_and_must_total_100(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        a, b = two(admin)
        services.set_shares(actor=owner, effective_from=DAY, percents={a.pk: "50", b.pk: "50"})
        later = DAY + datetime.timedelta(days=30)
        services.set_shares(actor=owner, effective_from=later, percents={a.pk: "70", b.pk: "30"})
        assert services.shares_on(DAY) == {a.pk: D("50.00"), b.pk: D("50.00")}
        assert services.shares_on(later)[a.pk] == D("70.00")
        with pytest.raises(PartnerError):
            services.set_shares(
                actor=owner, effective_from=later, percents={a.pk: "70", b.pk: "20"}
            )
