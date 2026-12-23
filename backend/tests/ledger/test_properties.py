"""Hypothesis ledger invariants (SRS 22.1, isolation test 13): random sequences of postings,
reversals and approvals across TWO farms at once. Every farm's trial balance always balances,
matches an independent model, and no journal line crosses farms."""

from __future__ import annotations

import datetime
from collections import defaultdict
from decimal import Decimal

import pytest
from django.db import connection, transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.approvals import services
from apps.approvals.models import Status
from apps.farms.context import farm_context
from apps.farms.models import Farm, FarmDomain
from apps.ledger import selectors
from apps.ledger.models import Account, JournalEntry, JournalLine
from apps.ledger.services import PARTY_RULES, LedgerError, LineSpec, post_entry, reverse_entry
from apps.ledger.starter import STARTER_ACCOUNTS, apply_starter_chart
from tests.conftest import make_member
from tests.probe_app.models import ProbeDocument

# Accounts that need a customer / financial account are covered by their own tests.
CODES = [code for code, _ in STARTER_ACCOUNTS if code not in PARTY_RULES]
DAY = datetime.date(2026, 11, 5)
cents = st.integers(min_value=1, max_value=500_000)
farm_idx = st.integers(min_value=0, max_value=1)

posting = st.tuples(
    st.just("post"),
    farm_idx,
    st.lists(st.tuples(st.sampled_from(CODES), cents), min_size=1, max_size=3),  # debits
    st.lists(st.tuples(st.sampled_from(CODES), st.integers(1, 100)), min_size=1, max_size=3),
)
reversal = st.tuples(st.just("reverse"), farm_idx, st.integers(0, 50))
document = st.tuples(
    st.just("doc"), farm_idx, cents, st.sampled_from(["approve", "approve", "reject", "cancel"])
)
operations = st.lists(st.one_of(posting, reversal, document), max_size=25)


def money(c: int) -> Decimal:
    return Decimal(c) / 100


def balanced_credits(
    debits: list[tuple[str, int]], weights: list[tuple[str, int]]
) -> list[tuple[str, int]]:
    """Split the debit total over the credit accounts so the entry balances."""
    total = sum(c for _, c in debits)
    credits = [(code, total * w // sum(x for _, x in weights)) for code, w in weights]
    credits = [(code, c) for code, c in credits if c > 0]
    drift = total - sum(c for _, c in credits)
    if not credits:
        return [(weights[0][0], total)]
    code, c = credits[-1]
    credits[-1] = (code, c + drift)
    return credits


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("restricted_login")
@settings(
    max_examples=40,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(ops=operations)
def test_two_farms_stay_balanced_isolated_and_match_the_model(ops: list[tuple]) -> None:  # type: ignore[type-arg]
    with transaction.atomic():
        farms = [Farm.objects.create(name=f"F{i}") for i in range(2)]
        for i, farm in enumerate(farms):
            FarmDomain.objects.create(farm=farm, host=f"f{i}.localhost")
            with farm_context(farm):
                apply_starter_chart()
        owners = [make_member(f, "owner", role="owner") for f in farms]
        admins = [make_member(f, "adm", role="admin") for f in farms]
        model: list[dict[str, Decimal]] = [defaultdict(Decimal), defaultdict(Decimal)]
        entries: list[list[JournalEntry]] = [[], []]

        for op in ops:
            kind, i = op[0], op[1]
            farm = farms[i]
            with farm_context(farm):
                if kind == "post":
                    debits = op[2]
                    credits = balanced_credits(debits, op[3])
                    lines = [LineSpec(c, debit=money(v)) for c, v in debits] + [
                        LineSpec(c, credit=money(v)) for c, v in credits
                    ]
                    entries[i].append(post_entry(date=DAY, memo="p", lines=lines))
                    for c, v in debits:
                        model[i][c] += money(v)
                    for c, v in credits:
                        model[i][c] -= money(v)
                elif kind == "reverse":
                    originals = [e for e in entries[i] if e.reverses_id is None]
                    if not originals:
                        continue
                    target = originals[op[2] % len(originals)]
                    if JournalEntry.objects.filter(reverses=target).exists():
                        with pytest.raises(LedgerError):  # reversed once only
                            reverse_entry(target, reason="again")
                        continue
                    rev = reverse_entry(target, reason="r")
                    entries[i].append(rev)
                    for ln in target.lines.select_related("account"):
                        model[i][ln.account.code] -= ln.debit - ln.credit
                else:  # a document decided by the Owner
                    doc = services.create_document(
                        ProbeDocument,
                        actor=admins[i],
                        doc_date=DAY,
                        amount=money(op[2]),
                        memo="d",
                    )
                    decide = getattr(services, op[3])
                    if op[3] == "approve":
                        decide(doc, actor=owners[i])
                        model[i]["5000"] += money(op[2])
                        model[i]["4000"] -= money(op[2])
                    else:
                        decide(doc, actor=owners[i], reason="no")
                        assert ProbeDocument.objects.get(pk=doc.pk).status != Status.APPROVED

        # The deferred balanced-entry trigger must be happy before we look at anything.
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

        for i, farm in enumerate(farms):
            with farm_context(farm):
                rows = dict(selectors.trial_balance(DAY))
                assert sum(rows.values()) == Decimal("0.00")  # the trial balance balances
                for code, balance in rows.items():
                    assert balance == model[i].get(code, Decimal("0.00")), (i, code)

        # No journal line crosses farms. Checked per farm under RLS: a farm sees only its own rows,
        # and every link of its lines points at that same farm's accounts and entries.
        for farm in farms:
            with farm_context(farm):
                account_ids = set(Account.objects.values_list("id", flat=True))
                entry_ids = set(JournalEntry.objects.values_list("id", flat=True))
                assert len(account_ids) == len(STARTER_ACCOUNTS)
                assert not JournalLine.all_farms.exclude(farm_id=farm.pk).exists()  # RLS hides B
                assert not JournalEntry.all_farms.exclude(farm_id=farm.pk).exists()
                for line in JournalLine.objects.all():
                    assert line.account_id in account_ids and line.entry_id in entry_ids
                for entry in JournalEntry.objects.exclude(reverses=None):
                    assert entry.reverses_id in entry_ids
        transaction.set_rollback(True)  # leave nothing behind between examples
