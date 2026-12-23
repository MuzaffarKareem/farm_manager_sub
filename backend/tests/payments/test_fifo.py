"""FIFO allocator (FR-P2, FR-S8, FR-C3): a pure function, tested alone."""

from __future__ import annotations

import datetime
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from apps.payments.fifo import Debit, Receipt, allocate

D = Decimal
d = datetime.date


def debit(i: int, day: int, amount: str, *, ob: bool = False, direct: str = "0") -> Debit:
    return Debit(
        key=f"d{i}", date=d(2026, 11, day), is_opening=ob, amount=D(amount), direct_credit=D(direct)
    )


def rec(i: int, day: int, amount: str) -> Receipt:
    return Receipt(key=f"p{i}", date=d(2026, 11, day), amount=D(amount))


def test_oldest_invoice_is_settled_first() -> None:
    r = allocate([debit(2, 9, "50"), debit(1, 5, "100")], [rec(1, 10, "120")])
    by = {s.key: s for s in r.debits}
    assert (by["d1"].paid, by["d1"].status) == (D("100"), "paid")
    assert (by["d2"].paid, by["d2"].status) == (D("20"), "partly_paid")
    assert r.credit == D("0")


def test_leftover_is_customer_credit() -> None:
    r = allocate([debit(1, 5, "100")], [rec(1, 6, "130")])
    assert r.debits[0].status == "paid" and r.credit == D("30")


def test_unpaid_when_nothing_received() -> None:
    r = allocate([debit(1, 5, "100")], [])
    assert (r.debits[0].paid, r.debits[0].status, r.debits[0].due) == (D("0"), "unpaid", D("100"))


def test_credit_before_any_invoice_covers_the_next_invoice() -> None:
    r = allocate([debit(1, 9, "80")], [rec(1, 2, "200")])  # paid in advance
    assert r.debits[0].status == "paid" and r.credit == D("120")


def test_opening_balance_comes_before_an_invoice_of_the_same_day() -> None:
    r = allocate([debit(1, 5, "100"), debit(2, 5, "100", ob=True)], [rec(1, 6, "100")])
    by = {s.key: s.status for s in r.debits}
    assert by == {"d2": "paid", "d1": "unpaid"}


def test_same_day_ties_break_by_key_order_of_creation() -> None:
    r = allocate([debit(2, 5, "10"), debit(1, 5, "10")], [rec(1, 6, "10")])
    assert {s.key: s.status for s in r.debits} == {"d1": "paid", "d2": "unpaid"}


def test_direct_credits_reduce_what_is_owed_first() -> None:
    r = allocate([debit(1, 5, "100", direct="40"), debit(2, 6, "100")], [rec(1, 7, "70")])
    by = {s.key: s for s in r.debits}
    assert by["d1"].paid == D("100") and by["d1"].status == "paid"  # 40 direct + 60 of the payment
    assert by["d2"].paid == D("10") and by["d2"].status == "partly_paid"


def test_each_payment_reports_what_it_settled() -> None:
    r = allocate([debit(1, 5, "100"), debit(2, 6, "50")], [rec(1, 7, "60"), rec(2, 8, "70")])
    assert r.receipts[0].applied == [("d1", D("60"))] and r.receipts[0].to_credit == D("0")
    assert r.receipts[1].applied == [("d1", D("40")), ("d2", D("30"))]
    assert r.credit == D("0") and r.debits[1].due == D("20")


def test_a_payment_dated_before_an_invoice_still_pays_the_oldest_open_one() -> None:
    r = allocate([debit(1, 5, "100")], [rec(1, 2, "30")])
    assert r.debits[0].paid == D("30")


def test_cents_never_drift() -> None:
    r = allocate([debit(1, 5, "0.10"), debit(2, 6, "0.20")], [rec(1, 7, "0.30")])
    assert all(s.status == "paid" for s in r.debits) and r.credit == D("0.00")


money = st.integers(1, 100_000).map(lambda c: D(c) / 100)
debits_st = st.lists(
    st.builds(
        lambda i, day, amt, ob: Debit(f"d{i}", d(2026, 11, day), ob, amt, D("0")),
        st.integers(0, 10**6),
        st.integers(1, 28),
        money,
        st.booleans(),
    ),
    max_size=8,
    unique_by=lambda x: x.key,
)
receipts_st = st.lists(
    st.builds(
        lambda i, day, amt: Receipt(f"p{i}", d(2026, 11, day), amt),
        st.integers(0, 10**6),
        st.integers(1, 28),
        money,
    ),
    max_size=8,
    unique_by=lambda x: x.key,
)


@given(debits=debits_st, receipts=receipts_st)
def test_allocation_invariants(debits: list[Debit], receipts: list[Receipt]) -> None:
    r = allocate(debits, receipts)
    total_in = sum((x.amount for x in receipts), D("0"))
    for s in r.debits:
        assert D("0") <= s.paid <= s.amount and s.due == s.amount - s.paid  # never overpaid
        assert s.status == ("paid" if s.due == 0 else "unpaid" if s.paid == 0 else "partly_paid")
    assert sum((s.paid for s in r.debits), D("0")) + r.credit == total_in  # money is conserved
    assert (
        sum((a for x in r.receipts for _, a in x.applied), D("0"))
        + sum((x.to_credit for x in r.receipts), D("0"))
        == total_in
    )
    if r.credit > 0:
        assert all(s.due == 0 for s in r.debits)  # credit only exists when everything is paid
    # oldest first: once a debit has a balance due, every later one has had nothing applied
    seen_open = False
    for s in r.debits:
        if seen_open:
            assert s.paid == 0
        if s.due > 0:
            seen_open = True
