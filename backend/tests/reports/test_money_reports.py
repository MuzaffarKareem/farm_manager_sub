"""M6b: cash book, trial balance, money check, day summary (FR-RP5, RP7, RP11, RP12)."""

from __future__ import annotations

import pytest

from apps.approvals import services as approvals
from apps.cash import services as cash_services
from apps.cash.models import FinancialAccount
from apps.expenses import services as expenses
from apps.expenses.models import ExpenseHead
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.masters import services as masters
from apps.partners import services as partners
from apps.payments import services as payments
from apps.purchases import services as purchases
from tests.conftest import make_member
from tests.reports.helpers import D1, D2, A, B, egg, get, invoice, login, pay

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]


def ok(doc, owner):  # type: ignore[no-untyped-def]
    return approvals.approve(doc, actor=owner)


@pytest.fixture
def world(farm: Farm, owner, admin):  # type: ignore[no-untyped-def]
    """Every kind of money document on two days. Cash starts 10,000 and the bank 2,000.

    D1: Ali's 4,000 invoice, 1,500 paid in cash and 500 into the bank; expense 300 from cash;
    200 paid personally by Amir; Mill's 1,100 bill (1,200 less 100) with 400 paid from cash.
    D2: transfer 1,000 cash to bank; cash counted 50 short; 700 money in; Amir withdraws 600
    and is reimbursed 100; Bina pays 800 and is refunded 300. A 50 expense is made, approved
    and reversed (it must change nothing).
    """
    with farm_context(farm):
        bank = cash_services.add_bank_account(actor=owner, name="Bank")
        amir = partners.create_partner(actor=owner, name="Amir")
        cash = FinancialAccount.objects.get(kind="farm_cash")
        ali = masters.create_customer(actor=admin, name="Ali")
        bina = masters.create_customer(actor=admin, name="Bina")
        head = ExpenseHead.objects.order_by("pk").first()
        assert head is not None
        for acc, amount in ((cash, "10000.00"), (bank, "2000.00")):
            ok(
                cash_services.create_opening_balance(
                    actor=owner, financial_account_id=acc.pk, amount=amount, doc_date=D1
                ),
                owner,
            )
        invoice(admin, owner, ali, [egg(box=1)], D1)
        for acc, amount in ((cash, "1500.00"), (bank, "500.00")):
            ok(
                payments.create_payment(
                    actor=admin,
                    customer_id=ali.pk,
                    financial_account_id=acc.pk,
                    amount=amount,
                    doc_date=D1,
                ),
                owner,
            )
        ok(
            expenses.create_expense(
                actor=admin,
                head_id=head.pk,
                amount="300.00",
                doc_date=D1,
                financial_account_id=cash.pk,
            ),
            owner,
        )
        ok(
            expenses.create_expense(
                actor=admin,
                head_id=head.pk,
                amount="200.00",
                doc_date=D1,
                paid_by_partner_id=amir.pk,
            ),
            owner,
        )
        mill = purchases.create_vendor(actor=admin, name="Mill")
        item = purchases.create_item(actor=admin, name="Mash", unit_label="Bag", head_id=head.pk)
        ok(
            purchases.create_bill_with_payments(
                actor=admin,
                vendor_id=mill.pk,
                doc_date=D1,
                discount="100.00",
                lines=[{"item_id": item.pk, "quantity": "10", "rate": "120.00"}],
                payments=[{"financial_account_id": cash.pk, "amount": "400.00"}],
            ),
            owner,
        )
        for doc in purchases.VendorPayment.objects.filter(status="pending"):
            ok(doc, owner)
        ok(
            cash_services.create_transfer(
                actor=admin,
                from_account_id=cash.pk,
                to_account_id=bank.pk,
                amount="1000.00",
                doc_date=D2,
            ),
            owner,
        )
        ok(
            cash_services.create_adjustment(
                actor=admin,
                financial_account_id=cash.pk,
                direction="short",
                amount="50.00",
                doc_date=D2,
            ),
            owner,
        )
        ok(
            expenses.create_money_in(
                actor=admin,
                financial_account_id=cash.pk,
                amount="700.00",
                doc_date=D2,
                memo="Loan from a friend",
            ),
            owner,
        )
        ok(
            partners.create_withdrawal(
                actor=admin,
                partner_id=amir.pk,
                financial_account_id=cash.pk,
                amount="600.00",
                doc_date=D2,
            ),
            owner,
        )
        ok(
            expenses.create_reimbursement(
                actor=admin,
                partner_id=amir.pk,
                financial_account_id=cash.pk,
                amount="100.00",
                doc_date=D2,
            ),
            owner,
        )
        pay(admin, owner, bina, "800.00", D2)
        ok(
            payments.create_refund(
                actor=admin,
                customer_id=bina.pk,
                financial_account_id=cash.pk,
                amount="300.00",
                doc_date=D2,
            ),
            owner,
        )
        mistake = ok(
            expenses.create_expense(
                actor=admin,
                head_id=head.pk,
                amount="50.00",
                doc_date=D2,
                financial_account_id=cash.pk,
            ),
            owner,
        )
        approvals.reverse(mistake, actor=owner, reason="entered twice")
        waiting = expenses.create_expense(
            actor=admin, head_id=head.pk, amount="5.00", doc_date=D2, financial_account_id=cash.pk
        )
        assert waiting.status == "pending"
        return {"cash": cash.pk, "bank": bank.pk, "amir": amir.pk, "head": head.name}


def fetch(path: str, user: str = "owner", host: str = A):  # type: ignore[no-untyped-def]
    r = get(login(host, user), path, host)
    return r


def body(path: str):  # type: ignore[no-untyped-def]
    r = fetch(path)
    assert r.status_code == 200, r.content
    return r.json()


# cash: 10000 + 1500 - 300 - 400 - 1000 - 50 + 700 - 600 - 100 + 800 - 300 = 9,950... see below
# D1 cash: 10000 + 1500 - 300 - 400 = 10,800;  D2 cash: -1000 -50 +700 -600 -100 +800 -300 = -550
CASH_D1, CASH_END = "10800.00", "10250.00"
BANK_D1, BANK_END = "2500.00", "3500.00"


def test_the_money_check_agrees_with_the_journal_on_every_date(world, owner) -> None:  # type: ignore[no-untyped-def]
    for day, cash_held, bank_held in (
        ("2026-11-05", CASH_D1, BANK_D1),
        ("2026-11-06", CASH_END, BANK_END),
        ("2026-12-31", CASH_END, BANK_END),
    ):
        data = body(f"/api/reports/money-check/?as_of={day}")
        assert data["ok"] is True and data["difference"] == "0.00", day
        by = {r["account"]: r for r in data["sections"][0]["rows"]}
        assert by["Farm Cash"]["holds"] == cash_held and by["Farm Cash"]["should"] == cash_held
        assert by["Bank"]["holds"] == bank_held and by["Bank"]["difference"] == "0.00"


def test_money_check_lines_come_from_the_documents(world, owner) -> None:  # type: ignore[no-untyped-def]
    data = body("/api/reports/money-check/?as_of=2026-11-06")
    lines = {r["line"]: r for r in data["rows"]}
    assert lines["Money at the start (opening balances)"]["amount"] == "12000.00"
    assert lines["Collected from customers"]["amount"] == "2800.00"  # 1500+500+800
    assert lines["Other money in"]["amount"] == "700.00"
    assert lines["Paid for expenses"]["amount"] == "-300.00"  # the partner-paid one is no cash
    assert lines["Paid to vendors"]["amount"] == "-400.00"
    assert lines["Paid to partners (withdrawals)"]["amount"] == "-600.00"
    assert lines["Paid to partners (reimbursements)"]["amount"] == "-100.00"
    assert lines["Refunded to customers"]["amount"] == "-300.00"
    assert lines["Cash counted short"]["amount"] == "-50.00"
    assert (
        lines["Transfers in"]["amount"] == "1000.00"
        and lines["Transfers out"]["amount"] == "-1000.00"
    )
    assert lines["Money we should have"]["amount"] == "13750.00"
    assert lines["Collected from customers"]["_drill"] == "PAY"
    owe = {r["line"]: r["amount"] for r in data["sections"][1]["rows"]}
    assert owe == {
        "Customers owe us": "1500.00",
        "We owe vendors": "700.00",
    }  # Ali 2,000 less Bina's 500 credit


def test_money_check_catches_a_ledger_that_disagrees_with_the_documents(
    world, owner, superuser_conn
) -> None:  # type: ignore[no-untyped-def]
    # damage the application would never do: a document's amount changed behind the ledger
    superuser_conn.execute(
        "UPDATE payments_payment SET amount = amount + 1 "
        "WHERE id = (SELECT min(id) FROM payments_payment)"
    )
    superuser_conn.commit()
    data = body("/api/reports/money-check/?as_of=2026-11-06")
    assert data["ok"] is False and data["difference"] == "1.00"


def test_trial_balance_report_balances_and_names_accounts(world, owner) -> None:  # type: ignore[no-untyped-def]
    data = body("/api/reports/trial-balance/?as_of=2026-11-06")
    assert data["balanced"] is True and data["totals"]["debit"] == data["totals"]["credit"]
    by = {r["code"]: r for r in data["rows"]}
    assert by["1010"]["name"] == "Farm Cash" and by["1010"]["debit"] == CASH_END
    assert by["1200"]["debit"] == "1500.00"
    assert by["2100"]["credit"] == "700.00"
    assert all(r["debit"] != "0.00" or r["credit"] != "0.00" for r in data["rows"])
    early = body("/api/reports/trial-balance/?as_of=2026-11-05")
    assert {r["code"]: r for r in early["rows"]}["1010"]["debit"] == CASH_D1
    assert early["balanced"] is True


def test_cash_book_runs_a_balance_and_closes_on_the_ledger(world, owner) -> None:  # type: ignore[no-untyped-def]
    cash = world["cash"]
    data = body(f"/api/reports/cash-book/?account={cash}&from=2026-11-06&to=2026-11-06")
    first = data["rows"][0]
    assert first["document"] == "Opening balance" and first["balance"] == CASH_D1
    assert data["totals"]["balance"] == CASH_END
    assert data["totals"]["received"] == "1550.00" and data["totals"]["paid_out"] == "2100.00"
    balances = [r["balance"] for r in data["rows"]]
    assert balances[-1] == CASH_END
    # the reversed 50 expense appears twice (original and reversal) and nets to nothing
    docs = [r["document"] for r in data["rows"]]
    assert any("(reversal)" in d for d in docs)
    assert data["account"]["name"] == "Farm Cash"


@pytest.mark.parametrize("query", ["", "account=abc", "account=999999"])
def test_cash_book_needs_one_of_this_farms_accounts(world, owner, query: str) -> None:  # type: ignore[no-untyped-def]
    assert fetch(f"/api/reports/cash-book/?{query}").status_code == 400


def test_cash_book_refuses_another_farms_account(world, owner, farm_b: Farm) -> None:  # type: ignore[no-untyped-def]
    make_member(farm_b, "boss-b", role="owner")
    with farm_context(farm_b):
        apply_starter_template()
        theirs = FinancialAccount.objects.get(kind="farm_cash").pk
    # ids come from one sequence per table, so this id belongs to Farm B only
    r = fetch(f"/api/reports/cash-book/?account={theirs}&from=2026-11-01&to=2026-11-30")
    assert r.status_code == 400
    own = fetch(f"/api/reports/cash-book/?account={theirs}", "boss-b", B)
    assert own.status_code == 200


def test_day_summary_one_day(world, owner) -> None:  # type: ignore[no-untyped-def]
    d1 = body("/api/reports/day-summary/?day=2026-11-05")
    top = {r["line"]: r["amount"] for r in d1["rows"]}
    assert top["Sales after discounts"] == "4000.00"
    assert top["Collected from customers"] == "2000.00"
    assert top["Expenses"] == "500.00"
    assert top["Vendor bills"] == "1100.00" and top["Paid to vendors"] == "400.00"
    sec = {s["title"]: s for s in d1["sections"]}
    money = {r["account"]: r for r in sec["Money by account"]["rows"]}
    assert (
        money["Farm Cash"]["opening"],
        money["Farm Cash"]["received"],
        money["Farm Cash"]["paid"],
        money["Farm Cash"]["closing"],
    ) == ("0.00", "11500.00", "700.00", CASH_D1)
    assert sec["Money by account"]["totals"]["closing"] == "13300.00"
    assert [r["amount"] for r in sec["Sales"]["rows"]] == ["4000.00"]
    assert {(r["head"], r["paid_from"]): r["amount"] for r in sec["Expenses by head"]["rows"]} == {
        (world["head"], "Farm Cash"): "300.00",
        (world["head"], "Paid by Amir"): "200.00",
    }
    kinds = {(r["kind"], r["amount"]) for r in sec["Vendor bills and payments"]["rows"]}
    assert kinds == {("Bill", "1100.00"), ("Payment", "400.00")}
    assert {(r["kind"]) for r in sec["Other money movements"]["rows"]} == {"Opening balance"}
    owed = {r["line"]: r["amount"] for r in sec["Owed (end of day)"]["rows"]}
    assert owed == {"Customers owe us": "2000.00", "We owe vendors": "700.00"}
    assert sec["Reversals dated this day"]["rows"] == []


def test_day_summary_second_day_shows_movements_reversal_and_waiting(world, owner) -> None:  # type: ignore[no-untyped-def]
    d2 = body("/api/reports/day-summary/?day=2026-11-06")
    top = {r["line"]: r["amount"] for r in d2["rows"]}
    assert top["Expenses"] == "0.00"  # the 50 was reversed: counted nowhere
    assert top["Paid to partners"] == "700.00" and top["Refunded to customers"] == "300.00"
    assert top["Other money in"] == "700.00" and top["Collected from customers"] == "800.00"
    sec = {s["title"]: s for s in d2["sections"]}
    kinds = sorted(r["kind"] for r in sec["Other money movements"]["rows"])
    assert kinds == [
        "Cash adjustment",
        "Customer refund",
        "Money in",
        "Partner reimbursement",
        "Partner withdrawal",
        "Transfer",
    ]
    rev = sec["Reversals dated this day"]["rows"]
    assert len(rev) == 1 and rev[0]["reason"] == "entered twice"
    waiting = {r["line"]: r["count"] for r in sec["Entries waiting approval"]["rows"]}
    assert waiting == {"Dated this day": 1, "All dates": 1}
    money = {r["account"]: r for r in sec["Money by account"]["rows"]}
    assert money["Farm Cash"]["opening"] == CASH_D1 and money["Farm Cash"]["closing"] == CASH_END
    partner = sec["Partner balances (end of day)"]["rows"][0]
    assert partner["partner"] == "Amir" and partner["owed"] == "100.00"  # 200 spent, 100 repaid


def test_the_new_reports_download_as_csv(world, owner) -> None:  # type: ignore[no-untyped-def]
    cash = world["cash"]
    for path in (
        "trial-balance/?as_of=2026-11-06",
        "money-check/?as_of=2026-11-06",
        "day-summary/?day=2026-11-06",
        f"cash-book/?account={cash}",
    ):
        r = fetch(f"/api/reports/{path}{'&' if '?' in path else '?'}as=csv")
        assert r.status_code == 200 and r["Content-Type"].startswith("text/csv"), path
    text = fetch("/api/reports/day-summary/?day=2026-11-06&as=csv").content.decode()
    assert "Money by account" in text and "Entries waiting approval" in text
    assert "\n=" not in text


def test_these_reports_write_nothing_and_are_get_only(world, owner, farm) -> None:  # type: ignore[no-untyped-def]
    from apps.audit.models import AuditEvent
    from apps.ledger.models import JournalEntry

    with farm_context(farm):
        before = (JournalEntry.objects.count(), AuditEvent.objects.count())
    for path in ("trial-balance", "money-check", "day-summary", "cash-book"):
        fetch(f"/api/reports/{path}/?account={world['cash']}")
        assert login(A, "owner").post(f"/api/reports/{path}/", HTTP_HOST=A).status_code == 405
    with farm_context(farm):
        assert (JournalEntry.objects.count(), AuditEvent.objects.count()) == before


def test_bad_dates_are_a_400(world, owner) -> None:  # type: ignore[no-untyped-def]
    assert fetch("/api/reports/day-summary/?day=tomorrow").status_code == 400
    assert fetch("/api/reports/money-check/?as_of=2026-02-30").status_code == 400
