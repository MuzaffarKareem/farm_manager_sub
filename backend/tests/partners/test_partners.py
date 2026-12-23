"""Partners, custody accounts, shares, partner lines in the ledger (FR-PT1..PT4, FR-T6)."""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError

from apps.accounts.models import Membership
from apps.cash.models import FinancialAccount
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.ledger import selectors
from apps.ledger.models import Account, JournalEntry, JournalLine
from apps.ledger.services import LedgerError, LineSpec, post_entry, reverse_entry
from apps.partners import services
from apps.partners.models import Partner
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
def admin(farm: Farm):  # type: ignore[no-untyped-def]
    return make_member(farm, "adm", role="admin")


def custody_of(partner: Partner) -> FinancialAccount:
    return FinancialAccount.objects.get(partner=partner)


def spend_cash_line(account: FinancialAccount, amount: str) -> list[LineSpec]:
    return [account.line(credit=D(amount)), LineSpec("5000", debit=D(amount))]


# --- partners and their custody accounts -------------------------------------------------------


def test_a_partner_always_gets_one_custody_account(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = services.create_partner(actor=admin, name="  Bilal ", phone="0300")
        acct = custody_of(p)
        assert p.name == "Bilal" and acct.kind == "custody" and acct.ledger_code == "1300"
        assert acct.name == "Custody: Bilal" and not acct.holds_cash and acct.is_active
        services.update_partner(p, actor=admin, name="Bilal K")
        assert custody_of(p).name == "Custody: Bilal K"


def test_partner_names_and_required_fields(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        services.create_partner(actor=admin, name="Bilal")
        for bad in ("", "  ", "bilal"):
            with pytest.raises(PartnerError):
                services.create_partner(actor=admin, name=bad)
        with pytest.raises(PartnerError):
            services.update_partner(Partner.objects.get(), actor=admin, is_active=False)
        with pytest.raises(Exception):  # noqa: B017 - a stranger is refused
            services.create_partner(actor=None, name="X")


def test_a_custody_account_without_a_partner_is_refused_by_the_database(farm) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        with pytest.raises(IntegrityError), transaction.atomic():
            FinancialAccount.objects.create(name="Loose", kind="custody")
        with pytest.raises(IntegrityError), transaction.atomic():
            p = Partner.objects.create(name="P")
            FinancialAccount.objects.create(name="Bank with partner", kind="bank", partner=p)


def test_partners_are_never_deleted(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = services.create_partner(actor=admin, name="Bilal")
        with pytest.raises(ProtectedError):
            p.delete()  # its custody account holds a protected link


def test_a_partner_links_to_at_most_one_login_and_one_partner_per_login(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        a = services.create_partner(actor=admin, name="A")
        b = services.create_partner(actor=admin, name="B")
        member = Membership.objects.get(person=admin)
        a.membership = member
        a.save()
        b.membership = member
        with pytest.raises(IntegrityError), transaction.atomic():
            b.save()


# --- ledger rules for partner lines ------------------------------------------------------------


def test_party_rules_for_custody_payable_and_profit(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = services.create_partner(actor=admin, name="A")
        q = services.create_partner(actor=admin, name="B")
        custody, other = custody_of(p), custody_of(q)
        bad: list[list[LineSpec]] = [
            [
                LineSpec("1300", debit=D("1.00")),
                LineSpec("4900", credit=D("1.00")),
            ],  # nothing named
            [
                LineSpec("1300", debit=D("1.00"), partner_id=p.pk),
                LineSpec("4900", credit=D("1.00")),
            ],
            [  # another partner's custody account
                LineSpec("1300", debit=D("1.00"), partner_id=p.pk, financial_account_id=other.pk),
                LineSpec("4900", credit=D("1.00")),
            ],
            [LineSpec("2200", credit=D("1.00")), LineSpec("5000", debit=D("1.00"))],  # no partner
            [LineSpec("3100", credit=D("1.00")), LineSpec("3200", debit=D("1.00"))],
            [  # a partner on an account that takes none
                LineSpec("5000", debit=D("1.00"), partner_id=p.pk),
                LineSpec("4900", credit=D("1.00")),
            ],
            [  # a partner on a customer account
                LineSpec("2200", credit=D("1.00"), partner_id=p.pk, customer_id=1),
                LineSpec("5000", debit=D("1.00")),
            ],
            [
                LineSpec("2200", credit=D("1.00"), partner_id=999999),
                LineSpec("5000", debit=D("1.00")),
            ],
            [  # Farm Cash line that names a partner
                LineSpec(
                    "1010",
                    debit=D("1.00"),
                    partner_id=p.pk,
                    financial_account_id=FinancialAccount.objects.get(kind="farm_cash").pk,
                ),
                LineSpec("4900", credit=D("1.00")),
            ],
        ]
        for lines in bad:
            with pytest.raises(LedgerError):
                post_entry(date=DAY, memo="bad", lines=lines)
        post_entry(
            date=DAY,
            memo="ok",
            lines=[
                custody.line(debit=D("5.00")),
                LineSpec("2200", credit=D("5.00"), partner_id=p.pk),
            ],
        )
        post_entry(
            date=DAY,
            memo="ok2",
            lines=[
                LineSpec("3200", debit=D("7.00")),
                LineSpec("3100", credit=D("7.00"), partner_id=p.pk),
            ],
        )


def test_a_line_cannot_name_another_farms_partner_even_by_raw_insert(
    farm, farm_b: Farm, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm_b):
        apply_starter_template()
        foreign = Partner.objects.create(name="Foreign")
    with farm_context(farm):
        with pytest.raises(IntegrityError), transaction.atomic():
            entry = JournalEntry.objects.create(number="JE-RAW", date=DAY, memo="x")
            JournalLine.objects.create(
                entry=entry,
                account=Account.objects.get(code="2200"),
                credit=D("1.00"),
                partner_id=foreign.pk,
            )
        with pytest.raises(IntegrityError), transaction.atomic():
            FinancialAccount.objects.create(name="Steal", kind="custody", partner_id=foreign.pk)


def test_custody_may_go_negative_and_reversal_keeps_the_partner(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = services.create_partner(actor=admin, name="A")
        custody = custody_of(p)
        entry = post_entry(
            date=DAY, memo="spent for the farm", lines=spend_cash_line(custody, "300.00")
        )
        assert selectors.financial_account_balance(custody.pk) == D(
            "-300.00"
        )  # flagged, not blocked
        assert services.balances(p.pk)["custody"] == D("-300.00")
        reverse_entry(entry, reason="oops")
        assert services.balances(p.pk)["custody"] == D("0.00")


def test_three_balances_are_kept_apart(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = services.create_partner(actor=admin, name="A")
        custody = custody_of(p)
        post_entry(
            date=DAY,
            memo="custody",
            lines=[custody.line(debit=D("100.00")), LineSpec("4900", credit=D("100.00"))],
        )
        post_entry(
            date=DAY,
            memo="owed",
            lines=[
                LineSpec("5000", debit=D("40.00")),
                LineSpec("2200", credit=D("40.00"), partner_id=p.pk),
            ],
        )
        post_entry(
            date=DAY,
            memo="profit",
            lines=[
                LineSpec("3200", debit=D("500.00")),
                LineSpec("3100", credit=D("500.00"), partner_id=p.pk),
            ],
        )
        post_entry(
            date=DAY,
            memo="drew",
            lines=[
                LineSpec("3100", debit=D("700.00"), partner_id=p.pk),
                LineSpec("4900", credit=D("700.00")),
            ],
        )
        assert services.balances(p.pk) == {
            "custody": D("100.00"),
            "payable": D("40.00"),
            "profit": D("-200.00"),  # over-drawn
        }


def test_deactivating_needs_all_balances_nil(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = services.create_partner(actor=admin, name="A")
        post_entry(
            date=DAY,
            memo="owed",
            lines=[
                LineSpec("5000", debit=D("1.00")),
                LineSpec("2200", credit=D("1.00"), partner_id=p.pk),
            ],
        )
        with pytest.raises(PartnerError):
            services.set_active(p, actor=admin, active=False)
        post_entry(
            date=DAY,
            memo="paid",
            lines=[
                LineSpec("2200", debit=D("1.00"), partner_id=p.pk),
                LineSpec("4900", credit=D("1.00")),
            ],
        )
        assert services.set_active(p, actor=admin, active=False).is_active is False


# --- shares ------------------------------------------------------------------------------------


def test_shares_must_cover_every_active_partner_and_total_100(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        a = services.create_partner(actor=admin, name="A")
        b = services.create_partner(actor=admin, name="B")
        day = datetime.date(2026, 1, 1)
        for bad in (
            {a.pk: "60"},
            {a.pk: "60", b.pk: "30"},
            {a.pk: "70", b.pk: "40"},
            {a.pk: "-10", b.pk: "110"},
            {a.pk: "33.333", b.pk: "66.667"},
            {a.pk: "x", b.pk: "100"},
        ):
            with pytest.raises(PartnerError):
                services.set_shares(actor=admin, effective_from=day, percents=bad)  # type: ignore[arg-type]
        services.set_shares(actor=admin, effective_from=day, percents={a.pk: "60", b.pk: "40"})
        assert services.shares_on(datetime.date(2026, 6, 1)) == {a.pk: D("60.00"), b.pk: D("40.00")}


def test_share_history_is_kept(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        a = services.create_partner(actor=admin, name="A")
        b = services.create_partner(actor=admin, name="B")
        services.set_shares(
            actor=admin, effective_from=datetime.date(2026, 1, 1), percents={a.pk: "50", b.pk: "50"}
        )
        services.set_shares(
            actor=admin, effective_from=datetime.date(2026, 7, 1), percents={a.pk: "70", b.pk: "30"}
        )
        assert services.shares_on(datetime.date(2026, 3, 1))[a.pk] == D("50.00")
        assert services.shares_on(datetime.date(2026, 9, 1))[a.pk] == D("70.00")
        assert (
            services.shares_on(datetime.date(2025, 12, 31)) == {}
        )  # nothing before the first date
        services.set_shares(
            actor=admin, effective_from=datetime.date(2026, 7, 1), percents={a.pk: "10", b.pk: "90"}
        )
        assert services.shares_on(datetime.date(2026, 9, 1))[a.pk] == D(
            "10.00"
        )  # same-date replace
        assert services.shares_on(datetime.date(2026, 3, 1))[a.pk] == D("50.00")


# --- statements --------------------------------------------------------------------------------


def test_partner_statements_run_per_balance(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = services.create_partner(actor=admin, name="A")
        post_entry(
            date=DAY,
            memo="owed 1",
            lines=[
                LineSpec("5000", debit=D("40.00")),
                LineSpec("2200", credit=D("40.00"), partner_id=p.pk),
            ],
        )
        post_entry(
            date=DAY + datetime.timedelta(days=2),
            memo="repaid",
            lines=[
                LineSpec("2200", debit=D("15.00"), partner_id=p.pk),
                LineSpec("4900", credit=D("15.00")),
            ],
        )
        s = selectors.partner_statement(p.pk, "payable", None, None)
        assert [r["balance"] for r in s["rows"]] == ["40.00", "25.00"]  # type: ignore[attr-defined]
        assert s["closing"] == "25.00" and float(s["closing"]) == float(
            services.balances(p.pk)["payable"]
        )  # type: ignore[arg-type]
        assert selectors.partner_statement(p.pk, "custody", None, None)["rows"] == []
        later = selectors.partner_statement(p.pk, "payable", DAY + datetime.timedelta(days=1), None)
        assert later["opening"] == "40.00" and later["closing"] == "25.00"
        with pytest.raises(ValueError):
            selectors.partner_statement(p.pk, "nope", None, None)
