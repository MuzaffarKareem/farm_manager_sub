"""EXP, RMB, MIN (FR-E2, E3, K7): exact posting shapes, payer rules, overdraft, totals, API."""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction
from django.test import Client

from apps.approvals import services as approvals
from apps.approvals.models import Status
from apps.approvals.services import NotOwner, Overdraft
from apps.cash import services as cash_services
from apps.cash.models import FinancialAccount
from apps.expenses import selectors as exp_selectors
from apps.expenses import services
from apps.expenses.models import Expense, ExpenseHead
from apps.expenses.services import ExpenseError
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.ledger import selectors
from apps.ledger.models import JournalLine
from apps.partners import services as partners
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


def head(name: str = "Feed") -> ExpenseHead:
    return ExpenseHead.objects.get(name=name)


def shape(doc):  # type: ignore[no-untyped-def]
    return {
        (ln.account.code, ln.debit, ln.credit, ln.partner_id)
        for ln in JournalLine.objects.filter(entry=doc.journal_entry).select_related("account")
    }


def spend(actor, **kw):  # type: ignore[no-untyped-def]
    return services.create_expense(
        actor=actor, head_id=head().pk, amount="100.00", doc_date=DAY, **kw
    )


# --- expenses -----------------------------------------------------------------------------------


def test_expense_from_cash_debits_the_head_and_credits_cash(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, cash(), "500.00")
        doc = spend(admin, financial_account_id=cash().pk)
        assert doc.number == "EXP-20261105-001"
        done = approvals.approve(doc, actor=owner)
        assert shape(done) == {
            ("5010", D("100.00"), D("0.00"), None),
            ("1010", D("0.00"), D("100.00"), None),
        }
        assert selectors.financial_account_balance(cash().pk) == D("400.00")
        assert done.describe() == "Feed: 100.00 from Farm Cash"


def test_expense_from_custody_carries_the_partner_on_the_1300_line(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = partners.create_partner(actor=admin, name="Bilal")
        custody = FinancialAccount.objects.get(partner=p)
        done = approvals.approve(spend(admin, financial_account_id=custody.pk), actor=owner)
        assert shape(done) == {
            ("5010", D("100.00"), D("0.00"), None),
            ("1300", D("0.00"), D("100.00"), p.pk),
        }
        assert partners.balances(p.pk)["custody"] == D("-100.00")  # may go negative


def test_expense_paid_personally_credits_what_the_farm_owes_the_partner(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = partners.create_partner(actor=admin, name="Bilal")
        done = approvals.approve(spend(admin, paid_by_partner_id=p.pk), actor=owner)
        assert shape(done) == {
            ("5010", D("100.00"), D("0.00"), None),
            ("2200", D("0.00"), D("100.00"), p.pk),
        }
        assert partners.balances(p.pk)["payable"] == D("100.00")
        assert done.describe() == "Feed: 100.00 paid by Bilal"


def test_expense_needs_exactly_one_way_of_paying(farm, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = partners.create_partner(actor=admin, name="Bilal")
        with pytest.raises(ExpenseError):
            spend(admin)
        with pytest.raises(ExpenseError):
            spend(admin, financial_account_id=cash().pk, paid_by_partner_id=p.pk)
        with pytest.raises(IntegrityError), transaction.atomic():  # and the database agrees
            Expense.objects.create(
                number="EXP-X", doc_date=DAY, head=head(), amount=D("1.00"), created_by=admin
            )


def test_expense_validation(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        for bad in ("0", "-5", "1.001", "x", ""):
            with pytest.raises(ExpenseError):
                services.create_expense(
                    actor=admin,
                    head_id=head().pk,
                    amount=bad,
                    doc_date=DAY,
                    financial_account_id=cash().pk,
                )
        with pytest.raises(ExpenseError):
            services.create_expense(
                actor=admin, head_id=99999, amount="1", doc_date=DAY, financial_account_id=cash().pk
            )
        services.set_head_active(head("Utilities"), actor=owner, active=False)
        with pytest.raises(ExpenseError):
            services.create_expense(
                actor=admin,
                head_id=head("Utilities").pk,
                amount="1",
                doc_date=DAY,
                financial_account_id=cash().pk,
            )
        with pytest.raises(NotOwner):
            approvals.approve(spend(admin, financial_account_id=cash().pk), actor=admin)


def test_expense_cannot_overdraw_cash_but_custody_can_go_negative(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, cash(), "99.99")
        doc = spend(admin, financial_account_id=cash().pk)
        with pytest.raises(Overdraft):
            approvals.approve(doc, actor=owner)
        doc.refresh_from_db()
        assert doc.status == Status.PENDING
        # an expense paid personally never touches cash, so it cannot overdraw
        p = partners.create_partner(actor=admin, name="A")
        assert (
            approvals.approve(spend(admin, paid_by_partner_id=p.pk), actor=owner).status
            == Status.APPROVED
        )


def test_editing_a_pending_expense_switches_the_payer_and_is_audited(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = partners.create_partner(actor=admin, name="A")
        doc = spend(admin, financial_account_id=cash().pk)
        approvals.edit_pending(
            doc, actor=admin, paid_by_partner=p.pk, financial_account=None, amount="42.00"
        )
        doc.refresh_from_db()
        assert (doc.financial_account_id, doc.paid_by_partner_id, doc.amount) == (
            None,
            p.pk,
            D("42.00"),
        )
        done = approvals.approve(doc, actor=owner)
        assert shape(done) == {
            ("5010", D("42.00"), D("0.00"), None),
            ("2200", D("0.00"), D("42.00"), p.pk),
        }


def test_reversing_an_expense_restores_the_money(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, cash(), "500.00")
        done = approvals.approve(spend(admin, financial_account_id=cash().pk), actor=owner)
        approvals.reverse(done, actor=owner, reason="duplicate")
        assert selectors.financial_account_balance(cash().pk) == D("500.00")
        rows = exp_selectors.totals_by_head(None, None)
        assert {r["head"]: r["total"] for r in rows}["Feed"] == "0.00"


# --- reimbursements -----------------------------------------------------------------------------


def test_reimbursement_pays_the_partner_back_and_is_never_an_expense(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = partners.create_partner(actor=admin, name="Bilal")
        fund(owner, cash(), "500.00")
        approvals.approve(spend(admin, paid_by_partner_id=p.pk), actor=owner)  # owed 100
        before = dict(selectors.trial_balance(DAY))
        r = services.create_reimbursement(
            actor=admin,
            partner_id=p.pk,
            financial_account_id=cash().pk,
            amount="60.00",
            doc_date=DAY,
        )
        done = approvals.approve(r, actor=owner)
        assert done.number == "RMB-20261105-001"
        assert shape(done) == {
            ("2200", D("60.00"), D("0.00"), p.pk),
            ("1010", D("0.00"), D("60.00"), None),
        }
        after = dict(selectors.trial_balance(DAY))
        assert after["5010"] == before["5010"]  # no expense
        assert all(v == before[k] for k, v in after.items() if k.startswith("5"))
        assert partners.balances(p.pk)["payable"] == D("40.00")


def test_overpaying_a_reimbursement_is_allowed_and_flagged_overdraft_is_not(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = partners.create_partner(actor=admin, name="Bilal")
        fund(owner, cash(), "100.00")
        r = services.create_reimbursement(
            actor=admin,
            partner_id=p.pk,
            financial_account_id=cash().pk,
            amount="100.00",
            doc_date=DAY,
        )
        approvals.approve(r, actor=owner)  # nothing owed: overpaid, allowed
        assert partners.balances(p.pk)["payable"] == D("-100.00")
        more = services.create_reimbursement(
            actor=admin,
            partner_id=p.pk,
            financial_account_id=cash().pk,
            amount="0.01",
            doc_date=DAY,
        )
        with pytest.raises(Overdraft):  # but cash is empty
            approvals.approve(more, actor=owner)
        custody = FinancialAccount.objects.get(partner=p)
        with pytest.raises(ExpenseError):  # paid from cash or a bank only
            services.create_reimbursement(
                actor=admin,
                partner_id=p.pk,
                financial_account_id=custody.pk,
                amount="1",
                doc_date=DAY,
            )


# --- money in -----------------------------------------------------------------------------------


def test_money_in_posts_to_other_income_or_back_onto_a_head(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        other = approvals.approve(
            services.create_money_in(
                actor=admin,
                financial_account_id=cash().pk,
                amount="30.00",
                doc_date=DAY,
                memo="Sold old sacks",
            ),
            actor=owner,
        )
        assert shape(other) == {
            ("1010", D("30.00"), D("0.00"), None),
            ("4900", D("0.00"), D("30.00"), None),
        }
        assert other.number == "MIN-20261105-001"
        back = approvals.approve(
            services.create_money_in(
                actor=admin,
                financial_account_id=cash().pk,
                amount="10.00",
                doc_date=DAY,
                memo="Supplier refund",
                head_id=head().pk,
            ),
            actor=owner,
        )
        assert shape(back) == {
            ("1010", D("10.00"), D("0.00"), None),
            ("5010", D("0.00"), D("10.00"), None),
        }
        assert {r["head"]: r["total"] for r in exp_selectors.totals_by_head(None, None)}[
            "Feed"
        ] == "-10.00"
        assert back.describe() == "10.00 into Farm Cash (returned on Feed)"


def test_money_in_into_custody_names_the_partner(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        p = partners.create_partner(actor=admin, name="Bilal")
        custody = FinancialAccount.objects.get(partner=p)
        done = approvals.approve(
            services.create_money_in(
                actor=admin,
                financial_account_id=custody.pk,
                amount="5.00",
                doc_date=DAY,
                memo="Gift",
            ),
            actor=owner,
        )
        assert ("1300", D("5.00"), D("0.00"), p.pk) in shape(done)


@pytest.mark.parametrize("memo", ["", "   ", None])
def test_money_in_needs_a_memo(farm, admin, memo) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm), pytest.raises(ExpenseError):
        services.create_money_in(
            actor=admin, financial_account_id=cash().pk, amount="1", doc_date=DAY, memo=memo
        )
    with farm_context(farm):
        doc = services.create_money_in(
            actor=admin, financial_account_id=cash().pk, amount="1", doc_date=DAY, memo="ok"
        )
        with pytest.raises(ExpenseError):
            approvals.edit_pending(doc, actor=admin, memo=" ")


# --- totals by head -----------------------------------------------------------------------------


def test_totals_by_head_respect_the_period_and_only_count_approved(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, cash(), "1000.00")
        for day, name, amt in (
            (DAY, "Feed", "100.00"),
            (DAY + datetime.timedelta(days=40), "Feed", "50.00"),
            (DAY, "Transport", "20.00"),
        ):
            doc = services.create_expense(
                actor=admin,
                head_id=head(name).pk,
                amount=amt,
                doc_date=day,
                financial_account_id=cash().pk,
            )
            approvals.approve(doc, actor=owner)
        spend(admin, financial_account_id=cash().pk)  # still pending: not counted
        everything = {r["head"]: r["total"] for r in exp_selectors.totals_by_head(None, None)}
        assert everything["Feed"] == "150.00" and everything["Transport"] == "20.00"
        first = {
            r["head"]: r["total"]
            for r in exp_selectors.totals_by_head(DAY, DAY + datetime.timedelta(days=10))
        }
        assert first["Feed"] == "100.00" and first["Medicine & Vaccines"] == "0.00"


# --- API ----------------------------------------------------------------------------------------


def login(host: str, user: str) -> Client:
    c = Client()
    r = c.post(
        "/api/auth/login/",
        {"username": user, "password": "correct-horse-1"},
        content_type="application/json",
        HTTP_HOST=host,
    )
    assert r.status_code == 200
    return c


def call(c: Client, method: str, path: str, host: str, data=None, key: str | None = None):  # type: ignore[no-untyped-def]
    extra = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    return getattr(c, method)(
        path,
        data if data is not None else {},
        content_type="application/json",
        HTTP_HOST=host,
        **extra,
    )


A, B = "farm-a.localhost", "farm-b.localhost"


def test_api_end_to_end_and_queue_summary(farm, owner, admin, farm_b: Farm) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        cash_id = cash().pk
        feed = head().pk
        p = partners.create_partner(actor=owner, name="Bilal")
    make_member(farm_b, "boss-b", role="owner")
    with farm_context(farm_b):
        apply_starter_template()
    o, a = login(A, "owner"), login(A, "adm")
    call(
        o,
        "post",
        "/api/cash/opening-balances/",
        A,
        {
            "financial_account_id": cash_id,
            "amount": "300.00",
            "doc_date": "2026-11-05",
            "approve_now": True,
        },
        key="k0",
    )
    body = {
        "head_id": feed,
        "amount": "75.50",
        "doc_date": "2026-11-05",
        "financial_account_id": cash_id,
        "memo": "30 bags",
    }
    assert call(a, "post", "/api/expenses/expenses/", A, body).status_code == 400  # needs a key
    made = call(a, "post", "/api/expenses/expenses/", A, {**body, "approve_now": True}, key="k1")
    assert made.status_code == 201 and made.json()["status"] == "pending"  # Admin cannot approve
    assert (
        call(
            a, "post", "/api/expenses/expenses/", A, {**body, "approve_now": True}, key="k1"
        ).json()
        == made.json()
    )
    queue = o.get("/api/approvals/queue/", HTTP_HOST=A).json()
    assert [r["summary"] for r in queue] == ["Feed: 75.50 from Farm Cash"]
    assert call(o, "post", f"/api/approvals/EXP/{made.json()['id']}/approve/", A).status_code == 200
    r = call(
        o,
        "post",
        "/api/expenses/expenses/",
        A,
        {**body, "financial_account_id": None, "paid_by_partner_id": p.pk, "approve_now": True},
        key="k2",
    )
    assert r.status_code == 201 and r.json()["status"] == "approved"
    assert (
        call(
            o,
            "post",
            "/api/expenses/expenses/",
            A,
            {**body, "financial_account_id": cash_id, "paid_by_partner_id": p.pk},
            key="k3",
        ).status_code
        == 400
    )
    over = call(
        o,
        "post",
        "/api/expenses/expenses/",
        A,
        {**body, "amount": "9999.00", "approve_now": True},
        key="k4",
    )
    assert over.status_code == 409
    listing = o.get(
        f"/api/expenses/expenses/?from=2026-11-01&to=2026-11-30&head={feed}", HTTP_HOST=A
    ).json()
    assert (
        listing["count"] == 2 and listing["total"] == "151.00"
    )  # the refused one left nothing behind
    rb = call(
        o,
        "post",
        "/api/expenses/reimbursements/",
        A,
        {
            "partner_id": p.pk,
            "financial_account_id": cash_id,
            "amount": "100.00",
            "doc_date": "2026-11-06",
            "approve_now": True,
        },
        key="k5",
    )
    assert rb.status_code == 201 and rb.json()["overpaid"] is True  # owed 75.50, paid 100
    mi = call(
        a,
        "post",
        "/api/expenses/money-in/",
        A,
        {"financial_account_id": cash_id, "amount": "5.00", "doc_date": "2026-11-06"},
        key="k6",
    )
    assert mi.status_code == 400  # memo required
    mi = call(
        a,
        "post",
        "/api/expenses/money-in/",
        A,
        {
            "financial_account_id": cash_id,
            "amount": "5.00",
            "doc_date": "2026-11-06",
            "memo": "sacks",
        },
        key="k7",
    )
    assert mi.status_code == 201
    edited = call(
        a,
        "patch",
        f"/api/expenses/money-in/{mi.json()['id']}/",
        A,
        {"amount": "6.00", "head_id": feed},
    )
    assert (
        edited.status_code == 200
        and edited.json()["amount"] == "6.00"
        and edited.json()["head_id"] == feed
    )
    t = o.get("/api/expenses/totals/", HTTP_HOST=A).json()
    assert {x["head"]: x["total"] for x in t["rows"]}["Feed"] == "151.00" and t["total"] == "151.00"
    # heads
    h = call(o, "post", "/api/expenses/heads/", A, {"name": "Insurance"}, key="k8")
    assert h.status_code == 201 and h.json()["code"] == "5070"
    assert (
        call(o, "post", f"/api/expenses/heads/{h.json()['id']}/deactivate/", A).json()["is_active"]
        is False
    )
    # isolation
    b = login(B, "boss-b")
    exp_id = made.json()["id"]
    assert b.get(f"/api/expenses/expenses/{exp_id}/", HTTP_HOST=B).status_code == 404
    assert (
        call(b, "patch", f"/api/expenses/expenses/{exp_id}/", B, {"amount": "1"}).status_code == 404
    )
    assert b.get("/api/expenses/expenses/", HTTP_HOST=B).json()["rows"] == []
    foreign = call(b, "post", "/api/expenses/expenses/", B, {**body, "head_id": feed}, key="z1")
    assert foreign.status_code == 400
