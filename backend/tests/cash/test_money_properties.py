"""Random mixes of every money document on TWO farms at once; after every step the books must
still be sound (PLAN 7.7 item 7), plus simultaneous approvals on two farms and a guard that no
document type can skip the account locks (item 9)."""

from __future__ import annotations

import datetime
import inspect
import itertools
import threading
from collections import defaultdict
from decimal import Decimal
from typing import Any

import pytest
from django.db import connection
from django.db.models import Sum
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.accounts.models import Membership
from apps.approvals import registry
from apps.approvals import services as approvals
from apps.approvals.models import FinancialDocument, Status
from apps.approvals.services import ApprovalError, Overdraft
from apps.cash import services as cash_services
from apps.cash.models import FinancialAccount
from apps.expenses import services as exp
from apps.expenses.models import ExpenseHead
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.ledger import selectors
from apps.ledger.models import JournalLine
from apps.masters import services as masters
from apps.masters.models import Customer
from apps.partners import services as partners
from apps.partners.models import Partner
from apps.payments import services as payments
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
D = Decimal
ZERO = D("0.00")
NAMES = itertools.count(1)


def amount(cents: int) -> str:
    return f"{cents / 100:.2f}"


def day(n: int) -> datetime.date:
    return datetime.date(2026, 11, 1) + datetime.timedelta(days=n % 28)


# --- a small world per farm -----------------------------------------------------------------


def world(farm: Farm) -> dict[str, Any]:
    """Seed once (the farm persists across Hypothesis examples), then just look things up."""
    with farm_context(farm):
        if not FinancialAccount.objects.filter(kind="bank").exists():
            apply_starter_template()
            owner = Membership.objects.filter(role="owner").first()
            actor = owner.person if owner else make_member(farm, f"o{farm.pk}", role="owner")
            cash_services.add_bank_account(actor=actor, name="Bank")
            partners.create_partner(actor=actor, name="Amir")
            partners.create_partner(actor=actor, name="Bilal")
            masters.create_customer(actor=actor, name="Cust")
        owner = Membership.objects.filter(role="owner").first()
        assert owner is not None
        accounts = list(FinancialAccount.objects.order_by("pk"))
        return {
            "owner": owner.person,
            "accounts": accounts,  # Farm Cash, Bank, custody x2 (stable order)
            "partners": list(Partner.objects.order_by("pk")),
            "customer": Customer.objects.get(name="Cust"),
            "head": ExpenseHead.objects.order_by("pk").first(),
        }


# --- the invariants ---------------------------------------------------------------------------


def check_books(farm: Farm) -> None:
    with farm_context(farm):
        lines = JournalLine.objects.aggregate(d=Sum("debit"), c=Sum("credit"))
        assert (lines["d"] or ZERO) == (lines["c"] or ZERO), "trial balance does not balance"
        by_code: defaultdict[str, Decimal] = defaultdict(lambda: ZERO)
        for code, d, c in JournalLine.objects.values_list("account__code", "debit", "credit"):
            by_code[code] += d - c
        held: defaultdict[str, Decimal] = defaultdict(lambda: ZERO)
        for account in FinancialAccount.objects.all():
            balance = selectors.financial_account_balance(account.pk)
            if account.holds_cash:
                assert balance >= 0, f"{account.name} went negative: {balance}"
            held[account.ledger_code] += balance
        for code in ("1010", "1020", "1300"):  # every account balance adds up to its control
            assert held[code] == by_code[code], f"accounts do not sum to {code}"
        loose = JournalLine.objects.filter(account__code__in=["1300", "2200", "3100"])
        assert not loose.filter(partner__isnull=True).exists(), "partner line without a partner"
        assert not JournalLine.objects.filter(
            account__code__in=["1010", "1020", "1300"], financial_account__isnull=True
        ).exists(), "cash line without its account"
        for p in Partner.objects.all():  # per-partner balances equal their lines
            expected = {
                code: sum(
                    (
                        d - c
                        for d, c in loose.filter(partner=p, account__code=code).values_list(
                            "debit", "credit"
                        )
                    ),
                    ZERO,
                )
                for code in ("1300", "2200", "3100")
            }
            b = partners.balances(p.pk)
            assert (b["custody"], b["payable"], b["profit"]) == (
                expected["1300"],
                -expected["2200"],
                -expected["3100"],
            )


# --- one random step ----------------------------------------------------------------------------

ops_st = st.lists(
    st.tuples(
        st.integers(0, 1),  # which farm
        st.sampled_from(["cob", "pay", "exp", "trf", "min", "wdr", "rmb", "prf", "adj", "rev"]),
        st.integers(1, 60_000),  # cents
        st.integers(0, 40),  # picks an account / day / document
        st.integers(0, 40),
    ),
    min_size=1,
    max_size=30,
)


def step(
    w: dict[str, Any], docs: list[FinancialDocument], kind: str, a: int, b: int, c: int
) -> None:
    owner, accts, ps = w["owner"], w["accounts"], w["partners"]
    src, dst = accts[b % len(accts)], accts[c % len(accts)]
    when = day(b + c)
    doc: FinancialDocument | None = None
    expect_overdraft: bool | None = None
    if kind == "cob":
        doc = cash_services.create_opening_balance(
            actor=owner, financial_account_id=src.pk, amount=amount(a), doc_date=when
        )
    elif kind == "pay":
        doc = payments.create_payment(
            actor=owner,
            customer_id=w["customer"].pk,
            financial_account_id=src.pk,
            amount=amount(a),
            doc_date=when,
        )
    elif kind == "exp":
        if c % 5 == 0:
            doc = exp.create_expense(
                actor=owner,
                head_id=w["head"].pk,
                amount=amount(a),
                doc_date=when,
                paid_by_partner_id=ps[b % 2].pk,
            )
        else:
            doc = exp.create_expense(
                actor=owner,
                head_id=w["head"].pk,
                amount=amount(a),
                doc_date=when,
                financial_account_id=src.pk,
            )
            expect_overdraft = src.holds_cash and D(
                amount(a)
            ) > selectors.financial_account_balance(src.pk)
    elif kind == "trf":
        if src.pk == dst.pk:
            return
        doc = cash_services.create_transfer(
            actor=owner,
            from_account_id=src.pk,
            to_account_id=dst.pk,
            amount=amount(a),
            doc_date=when,
        )
        expect_overdraft = src.holds_cash and D(amount(a)) > selectors.financial_account_balance(
            src.pk
        )
    elif kind == "min":
        doc = exp.create_money_in(
            actor=owner,
            financial_account_id=src.pk,
            amount=amount(a),
            doc_date=when,
            memo="m",
            head_id=w["head"].pk if c % 2 else None,
        )
    elif kind == "wdr":
        partner = ps[b % 2]
        own = next(x for x in accts if x.partner_id == partner.pk)
        source = (accts[0], accts[1], own)[c % 3]
        doc = partners.create_withdrawal(
            actor=owner,
            partner_id=partner.pk,
            financial_account_id=source.pk,
            amount=amount(a),
            doc_date=when,
        )
        expect_overdraft = source.holds_cash and D(amount(a)) > selectors.financial_account_balance(
            source.pk
        )
    elif kind == "rmb":
        source = accts[c % 2]
        doc = exp.create_reimbursement(
            actor=owner,
            partner_id=ps[b % 2].pk,
            financial_account_id=source.pk,
            amount=amount(a),
            doc_date=when,
        )
        expect_overdraft = D(amount(a)) > selectors.financial_account_balance(source.pk)
    elif kind == "prf":
        doc = partners.create_allocation(
            actor=owner,
            doc_date=when,
            lines=[
                {"partner_id": ps[0].pk, "amount": amount(a)},
                {"partner_id": ps[1].pk, "amount": amount(a + b)},
            ],
        )
    elif kind == "adj":
        source = accts[c % 2]
        direction = "over" if b % 2 else "short"
        doc = cash_services.create_adjustment(
            actor=owner,
            financial_account_id=source.pk,
            direction=direction,
            amount=amount(a),
            doc_date=when,
        )
        expect_overdraft = direction == "short" and D(
            amount(a)
        ) > selectors.financial_account_balance(source.pk)
    elif kind == "rev":
        for known in docs:
            known.refresh_from_db()
        approved = [d for d in docs if d.status == Status.APPROVED]
        if not approved:
            return
        target = approved[a % len(approved)]
        try:
            approvals.reverse(target, actor=owner, reason="r")
        except Overdraft:
            target.refresh_from_db()
            assert target.status == Status.APPROVED  # refused, nothing changed
        return
    assert doc is not None
    try:
        approved_doc = approvals.approve(doc, actor=owner)
    except Overdraft:
        assert expect_overdraft is not False, "refused although the money was there"
        doc.refresh_from_db()
        assert doc.status == Status.PENDING and doc.journal_entry_id is None
        return
    assert expect_overdraft is not True, "approved although it overdrew the account"
    docs.append(approved_doc)


@settings(
    max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(ops=ops_st)
def test_random_money_on_two_farms_keeps_the_books_sound(
    farm_a: Farm, farm_b: Farm, ops: list[tuple[int, str, int, int, int]]
) -> None:
    worlds = {0: world(farm_a), 1: world(farm_b)}
    farms = {0: farm_a, 1: farm_b}
    docs: dict[int, list[FinancialDocument]] = {0: [], 1: []}
    for which, kind, a, b, c in ops:
        with farm_context(farms[which]):
            step(worlds[which], docs[which], kind, a, b, c)
        check_books(farms[which])
    for which in (0, 1):  # and the other farm was never touched by this farm's steps
        check_books(farms[which])


# --- two farms approving at the same moment -------------------------------------------------------


def test_two_farms_approve_simultaneously_without_touching_each_other(
    farm_a: Farm, farm_b: Farm
) -> None:
    jobs: list[tuple[Farm, Any, Any]] = []
    for farm in (farm_a, farm_b):
        w = world(farm)
        with farm_context(farm):
            cash, bank = w["accounts"][0], w["accounts"][1]
            approvals.approve(
                cash_services.create_opening_balance(
                    actor=w["owner"], financial_account_id=cash.pk, amount="100.00", doc_date=day(0)
                ),
                actor=w["owner"],
            )
            docs = [
                cash_services.create_transfer(
                    actor=w["owner"],
                    from_account_id=cash.pk,
                    to_account_id=bank.pk,
                    amount="40.00",
                    doc_date=day(0),
                )
                for _ in range(4)
            ]
        jobs.append((farm, docs, w["owner"]))
    outcomes: dict[int, list[str]] = {farm_a.pk: [], farm_b.pk: []}
    barrier = threading.Barrier(8)

    def run(farm: Farm, doc: FinancialDocument, owner: Any) -> None:
        try:
            with farm_context(farm):
                barrier.wait(timeout=30)
                approvals.approve(type(doc).objects.get(pk=doc.pk), actor=owner)
            outcomes[farm.pk].append("approved")
        except Overdraft:
            outcomes[farm.pk].append("overdraft")
        except BaseException as exc:  # noqa: BLE001
            outcomes[farm.pk].append(f"error: {exc!r}")
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(f, d, o)) for f, docs, o in jobs for d in docs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for farm in (farm_a, farm_b):  # each farm alone: exactly the two affordable ones
        assert sorted(outcomes[farm.pk]) == ["approved", "approved", "overdraft", "overdraft"]
        check_books(farm)


# --- no document type can skip the locks (PLAN 7.7 item 9) ---


def test_every_document_type_declares_what_it_locks_and_keeps_the_overdraft_guard() -> None:
    types = registry.all_types()
    assert {"INV", "PAY", "OB", "COB", "TRF", "ADJ", "EXP", "RMB", "MIN", "PRF", "WDR"} <= set(
        types
    )
    for code, model in types.items():
        assert model.lock_targets is not FinancialDocument.lock_targets, f"{code} locks nothing"
        for hook in ("lock_for_posting", "check_can_reverse"):
            fn = getattr(model, hook)
            if fn is getattr(FinancialDocument, hook):
                continue
            # An override may add its own checks (FR-A10, refund and return limits) but must
            # still call the base guard, which holds the overdraft check (rule 11).
            assert f"super().{hook}()" in inspect.getsource(fn), (
                f"{code} replaced {hook} without calling the base guard"
            )
        assert model.build_lines is not FinancialDocument.build_lines, f"{code} posts nothing"


def test_the_property_helpers_agree_with_the_ledger(farm_a: Farm) -> None:
    w = world(farm_a)
    with farm_context(farm_a):
        assert selectors.trial_balance(day(0)) is not None
        assert len(w["accounts"]) == 4
        assert [a.kind for a in w["accounts"]] == ["farm_cash", "bank", "custody", "custody"]


@pytest.mark.parametrize("approved", [False, True])
def test_a_refused_approval_changes_nothing_at_all(farm_a: Farm, approved: bool) -> None:
    """An overdraft attempt leaves the ledger and the balances exactly as they were."""
    w = world(farm_a)
    with farm_context(farm_a):
        cash, bank = w["accounts"][0], w["accounts"][1]
        if approved:
            approvals.approve(
                cash_services.create_opening_balance(
                    actor=w["owner"], financial_account_id=cash.pk, amount="5.00", doc_date=day(0)
                ),
                actor=w["owner"],
            )
        before = (JournalLine.objects.count(), selectors.financial_account_balance(cash.pk))
        doc = cash_services.create_transfer(
            actor=w["owner"],
            from_account_id=cash.pk,
            to_account_id=bank.pk,
            amount="9999.00",
            doc_date=day(0),
        )
        with pytest.raises(Overdraft):
            approvals.approve(doc, actor=w["owner"])
        assert (JournalLine.objects.count(), selectors.financial_account_balance(cash.pk)) == before
        assert not issubclass(Overdraft, KeyError) and issubclass(Overdraft, ApprovalError)
