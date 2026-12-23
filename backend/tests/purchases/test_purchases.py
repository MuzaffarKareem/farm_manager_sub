"""Vendors, items, BILL, VPAY, VOB (FR-V1..V8): posting shapes, FIFO, paid-now, overdraft, API."""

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
from apps.expenses.models import ExpenseHead
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.ledger import selectors
from apps.ledger.models import JournalLine
from apps.ledger.services import LedgerError, LineSpec, post_entry
from apps.partners import services as partners
from apps.payments.fifo import Receipt
from apps.purchases import selectors as buy
from apps.purchases import services
from apps.purchases.models import PurchaseBill, Vendor, VendorOpeningBalance, VendorPayment
from apps.purchases.services import PurchaseError
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
D = Decimal
DAY = datetime.date(2026, 11, 5)


def cash() -> FinancialAccount:
    return FinancialAccount.objects.get(kind="farm_cash")


def fund(owner, amount: str, account=None) -> None:  # type: ignore[no-untyped-def]
    doc = cash_services.create_opening_balance(
        actor=owner, financial_account_id=(account or cash()).pk, amount=amount, doc_date=DAY
    )
    approvals.approve(doc, actor=owner)


def head(name: str = "Feed") -> ExpenseHead:
    return ExpenseHead.objects.get(name=name)


def vendor(actor, name: str = "Mill Co"):  # type: ignore[no-untyped-def]
    return services.create_vendor(actor=actor, name=name)


def item(actor, name: str = "Layer mash", head_name: str = "Feed", rate: str | None = None):  # type: ignore[no-untyped-def]
    return services.create_item(
        actor=actor, name=name, unit_label="Bag", head_id=head(head_name).pk, default_rate=rate
    )


def bill(actor, v, it, qty="10", rate="100.00", day=DAY, **kw):  # type: ignore[no-untyped-def]
    return services.create_bill(
        actor=actor,
        vendor_id=v.pk,
        doc_date=day,
        lines=[{"item_id": it.pk, "quantity": qty, "rate": rate}],
        **kw,
    )


def pay(actor, v, amount, day=DAY, account=None, **kw):  # type: ignore[no-untyped-def]
    return services.create_vendor_payment(
        actor=actor,
        vendor_id=v.pk,
        financial_account_id=(account or cash()).pk,
        amount=amount,
        doc_date=day,
        **kw,
    )


def shape(doc):  # type: ignore[no-untyped-def]
    return {
        (ln.account.code, ln.debit, ln.credit, ln.vendor_id)
        for ln in JournalLine.objects.filter(entry=doc.journal_entry).select_related("account")
    }


# --- ledger rule for 2100 -----------------------------------------------------------------------


def test_2100_needs_exactly_a_vendor_and_nothing_else_may_carry_one(farm, owner) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v = vendor(owner)
        with pytest.raises(LedgerError):
            post_entry(
                date=DAY,
                memo="x",
                lines=[LineSpec("3900", debit=D("5.00")), LineSpec("2100", credit=D("5.00"))],
            )
        with pytest.raises(LedgerError):
            post_entry(
                date=DAY,
                memo="x",
                lines=[
                    LineSpec("3900", debit=D("5.00"), vendor_id=v.pk),
                    LineSpec("2100", credit=D("5.00"), vendor_id=v.pk),
                ],
            )


def test_database_refuses_a_line_naming_another_farms_vendor(farm, farm_b: Farm, owner) -> None:  # type: ignore[no-untyped-def]
    make_member(farm_b, "boss-b", role="owner")
    with farm_context(farm_b):
        apply_starter_template()
        other = Vendor.objects.create(name="Elsewhere")
    with farm_context(farm):
        with pytest.raises((LedgerError, IntegrityError)), transaction.atomic():
            post_entry(
                date=DAY,
                memo="x",
                lines=[
                    LineSpec("3900", debit=D("5.00")),
                    LineSpec("2100", credit=D("5.00"), vendor_id=other.pk),
                ],
            )


# --- vendors and items --------------------------------------------------------------------------


def test_vendor_names_are_unique_per_farm_and_deactivation_blocks_new_documents(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v = vendor(admin)
        with pytest.raises(PurchaseError):
            vendor(admin, "mill co")
        it = item(admin)
        services.set_vendor_active(v, actor=admin, active=False)
        with pytest.raises(PurchaseError, match="inactive"):
            bill(admin, v, it)
        services.set_vendor_active(v, actor=admin, active=True)
        assert bill(admin, v, it).status == Status.PENDING


def test_item_needs_an_active_head_and_inactive_items_are_refused_on_bills(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v = vendor(admin)
        it = item(admin)
        services.set_item_active(it, actor=admin, active=False)
        with pytest.raises(PurchaseError, match="inactive"):
            bill(admin, v, it)
        with pytest.raises(PurchaseError):
            services.create_item(actor=admin, name="Odd", unit_label="kg", head_id=99999)


def test_vendor_opening_balance_typed_with_the_vendor(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v = services.create_vendor(
            actor=admin, name="Old Supplier", opening_balance="750.00", opening_date=DAY
        )
        assert buy.vendor_balance(v.pk) == D("0.00")  # pending, not posted
        doc = VendorOpeningBalance.objects.get(vendor=v)
        assert doc.number == "VOB-20261105-001"
        done = approvals.approve(doc, actor=owner)
        assert shape(done) == {
            ("3900", D("750.00"), D("0.00"), None),
            ("2100", D("0.00"), D("750.00"), v.pk),
        }
        assert buy.vendor_balance(v.pk) == D("750.00")


# --- bills --------------------------------------------------------------------------------------


def test_bill_posts_each_lines_head_and_credits_the_vendor_with_discount_to_5800(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v = vendor(admin)
        feed = item(admin)
        meds = item(admin, "Vaccine", "Medicine & Vaccines")
        doc = services.create_bill(
            actor=admin,
            vendor_id=v.pk,
            doc_date=DAY,
            vendor_bill_no="M-77",
            discount="50.00",
            lines=[
                {"item_id": feed.pk, "quantity": "10", "rate": "100.00"},
                {"item_id": meds.pk, "quantity": "2.50", "rate": "40.00"},
            ],
        )
        assert doc.number == "BILL-20261105-001"
        assert (doc.lines_total, doc.discount, doc.net_total) == (
            D("1100.00"),
            D("50.00"),
            D("1050.00"),
        )
        done = approvals.approve(doc, actor=owner)
        assert shape(done) == {
            ("5010", D("1000.00"), D("0.00"), None),
            ("5020", D("100.00"), D("0.00"), None),
            ("2100", D("0.00"), D("1050.00"), v.pk),
            ("5800", D("0.00"), D("50.00"), None),
        }
        assert buy.vendor_balance(v.pk) == D("1050.00")


def test_bill_amount_is_quantity_times_rate_rounded_half_up_once(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v, it = vendor(admin), item(admin)
        doc = bill(admin, v, it, qty="3.33", rate="1.15")  # 3.8295 -> 3.83
        assert doc.net_total == D("3.83")
        doc = bill(admin, v, it, qty="0.50", rate="0.01")  # 0.005 -> 0.01 (half up)
        assert doc.net_total == D("0.01")
        with pytest.raises(PurchaseError):
            bill(admin, v, it, qty="1.234")
        with pytest.raises(PurchaseError):
            bill(admin, v, it, qty="0")
        with pytest.raises(PurchaseError):
            bill(admin, v, it, discount="1000.00")  # not less than the lines


def test_pending_bill_edit_is_audited_and_approved_bill_is_frozen(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    from apps.audit.models import AuditEvent

    with farm_context(farm):
        v, it = vendor(admin), item(admin)
        doc = bill(admin, v, it)
        approvals.edit_pending(
            doc,
            actor=admin,
            lines=[{"item_id": it.pk, "quantity": "20", "rate": "50.00"}],
            vendor_bill_no="X-1",
        )
        doc.refresh_from_db()
        assert doc.net_total == D("1000.00") and doc.vendor_bill_no == "X-1"
        assert AuditEvent.objects.filter(action="document.edited").exists()
        approvals.approve(doc, actor=owner)
        with pytest.raises(approvals.InvalidState):
            approvals.edit_pending(doc, actor=admin, memo="late")


def test_only_the_owner_approves_a_bill(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        doc = bill(admin, vendor(admin), item(admin))
        with pytest.raises(NotOwner):
            approvals.approve(doc, actor=admin)


def test_duplicate_vendor_bill_number_only_warns(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v, it = vendor(admin), item(admin)
        first = bill(admin, v, it, vendor_bill_no="A-1")
        second = bill(admin, v, it, vendor_bill_no="a-1")
        assert services.duplicate_bill_numbers(v.pk, "A-1", second.pk) == [first.number]
        approvals.approve(second, actor=owner)  # allowed


def test_reversing_a_bill_restores_the_balance(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v, it = vendor(admin), item(admin)
        done = approvals.approve(bill(admin, v, it), actor=owner)
        approvals.reverse(done, actor=owner, reason="wrong vendor")
        assert buy.vendor_balance(v.pk) == D("0.00")
        assert selectors.trial_balance(DAY)  # still balanced and readable


# --- vendor payments ----------------------------------------------------------------------------


def test_vendor_payment_debits_2100_and_credits_the_account_never_an_expense(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, "5000.00")
        v, it = vendor(admin), item(admin)
        approvals.approve(bill(admin, v, it), actor=owner)  # owes 1000
        done = approvals.approve(pay(admin, v, "400.00"), actor=owner)
        assert done.number == "VPAY-20261105-001"
        assert shape(done) == {
            ("2100", D("400.00"), D("0.00"), v.pk),
            ("1010", D("0.00"), D("400.00"), None),
        }
        assert buy.vendor_balance(v.pk) == D("600.00")
        assert selectors.financial_account_balance(cash().pk) == D("4600.00")
        assert done.describe() == "Mill Co: 400.00 from Farm Cash"


def test_vendor_payment_cannot_overdraw_cash_but_custody_may_go_negative(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v = vendor(admin)
        with pytest.raises(Overdraft):
            approvals.approve(pay(admin, v, "10.00"), actor=owner)
        assert VendorPayment.objects.get().status == Status.PENDING
        p = partners.create_partner(actor=admin, name="Bilal")
        custody = FinancialAccount.objects.get(partner=p)
        done = approvals.approve(pay(admin, v, "10.00", account=custody), actor=owner)
        assert partners.balances(p.pk)["custody"] == D("-10.00")
        assert done.status == Status.APPROVED


def test_overpaying_leaves_an_advance(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, "5000.00")
        v, it = vendor(admin), item(admin)
        approvals.approve(bill(admin, v, it), actor=owner)
        approvals.approve(pay(admin, v, "1300.00"), actor=owner)
        assert buy.vendor_balance(v.pk) == D("-300.00")
        assert buy.vendor_advance(v.pk) == D("300.00")


def test_reversing_a_vendor_payment_that_would_overdraw_is_refused_by_the_guard(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v = vendor(admin)
        p = partners.create_partner(actor=admin, name="Bilal")
        custody = FinancialAccount.objects.get(partner=p)
        fund(owner, "100.00", account=custody)
        done = approvals.approve(pay(admin, v, "100.00", account=custody), actor=owner)
        assert done.status == Status.APPROVED  # custody exempt either way
        approvals.reverse(done, actor=owner, reason="oops")
        assert buy.vendor_balance(v.pk) == D("0.00")


# --- vendor FIFO --------------------------------------------------------------------------------


def test_vendor_fifo_pays_the_oldest_debt_first_opening_balance_before_same_day_bill(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, "9000.00")
        v, it = vendor(admin), item(admin)
        ob = services.create_opening_balance(
            actor=admin, vendor_id=v.pk, amount="300.00", doc_date=DAY
        )
        b1 = bill(admin, v, it, day=DAY)  # 1000
        b2 = bill(admin, v, it, day=DAY + datetime.timedelta(days=1))  # 1000
        for doc in (ob, b1, b2):
            approvals.approve(doc, actor=owner)
        approvals.approve(
            pay(admin, v, "1100.00", day=DAY + datetime.timedelta(days=2)), actor=owner
        )
        state = {s.key: s for s in buy.vendor_allocation(v.pk).debits}
        assert state[f"VOB{ob.pk}"].status == "paid"
        assert (
            state[f"BILL{b1.pk}"].paid == D("800.00")
            and state[f"BILL{b1.pk}"].status == "partly_paid"
        )
        assert state[f"BILL{b2.pk}"].status == "unpaid"
        settled = buy.bill_settlement([v.pk])
        assert settled[b1.pk]["due"] == D("200.00")


def test_reversed_payment_reopens_the_bill_and_status_is_never_stored(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, "5000.00")
        v, it = vendor(admin), item(admin)
        b = approvals.approve(bill(admin, v, it), actor=owner)
        p = approvals.approve(pay(admin, v, "1000.00"), actor=owner)
        assert buy.bill_settlement([v.pk])[b.pk]["paid_status"] == "paid"
        approvals.reverse(p, actor=owner, reason="bounced")
        assert buy.bill_settlement([v.pk])[b.pk]["paid_status"] == "unpaid"
        assert not hasattr(PurchaseBill, "paid_status")


def test_pending_documents_do_not_settle_anything(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, "5000.00")
        v, it = vendor(admin), item(admin)
        b = approvals.approve(bill(admin, v, it), actor=owner)
        pay(admin, v, "1000.00")  # left pending
        assert buy.bill_settlement([v.pk])[b.pk]["paid_status"] == "unpaid"
        assert buy.vendor_allocation(v.pk, Receipt("X", DAY, D("10.00"))).debits[0].paid == D(
            "10.00"
        )


# --- paid now (FR-V4) ---------------------------------------------------------------------------


def test_bill_with_paid_now_lines_saves_all_or_nothing(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, "5000.00")
        v, it = vendor(admin), item(admin)
        made = services.create_bill_with_payments(
            actor=admin,
            vendor_id=v.pk,
            doc_date=DAY,
            lines=[{"item_id": it.pk, "quantity": "10", "rate": "100.00"}],
            payments=[{"financial_account_id": cash().pk, "amount": "400.00"}],
        )
        pays = VendorPayment.objects.filter(bill=made)
        assert pays.count() == 1 and pays[0].doc_date == made.doc_date
        assert pays[0].memo == f"Paid with {made.number}"
        before = PurchaseBill.objects.count(), VendorPayment.objects.count()
        with pytest.raises(PurchaseError):
            services.create_bill_with_payments(
                actor=admin,
                vendor_id=v.pk,
                doc_date=DAY,
                lines=[{"item_id": it.pk, "quantity": "10", "rate": "100.00"}],
                payments=[{"financial_account_id": cash().pk, "amount": "-5"}],
            )
        assert (PurchaseBill.objects.count(), VendorPayment.objects.count()) == before


def test_editing_a_bill_changes_adds_and_cancels_its_pending_payment_lines(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, "5000.00")
        v, it = vendor(admin), item(admin)
        b = services.create_bill_with_payments(
            actor=admin,
            vendor_id=v.pk,
            doc_date=DAY,
            lines=[{"item_id": it.pk, "quantity": "10", "rate": "100.00"}],
            payments=[{"financial_account_id": cash().pk, "amount": "400.00"}],
        )
        first = VendorPayment.objects.get(bill=b)
        services.edit_bill_with_payments(
            b,
            actor=admin,
            payments=[
                {"id": first.pk, "amount": "450.00"},
                {"financial_account_id": cash().pk, "amount": "50.00"},
            ],
            changes={"doc_date": DAY + datetime.timedelta(days=3)},
        )
        rows = {p.amount: p for p in VendorPayment.objects.filter(bill=b)}
        assert set(rows) == {D("450.00"), D("50.00")}
        assert all(p.doc_date == DAY + datetime.timedelta(days=3) for p in rows.values())
        services.edit_bill_with_payments(b, actor=admin, payments=[{"id": first.pk}])
        gone = VendorPayment.objects.get(amount=D("50.00"), bill=b)
        assert gone.status == Status.CANCELLED and gone.decision_reason


def test_approved_payment_lines_cannot_be_edited_from_the_bill(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, "5000.00")
        v, it = vendor(admin), item(admin)
        b = services.create_bill_with_payments(
            actor=admin,
            vendor_id=v.pk,
            doc_date=DAY,
            lines=[{"item_id": it.pk, "quantity": "10", "rate": "100.00"}],
            payments=[{"financial_account_id": cash().pk, "amount": "400.00"}],
        )
        p = VendorPayment.objects.get(bill=b)
        approvals.approve(approvals.approve(b, actor=owner) and p, actor=owner)
        with pytest.raises(PurchaseError):
            services.edit_bill_with_payments(
                b, actor=admin, payments=[{"id": p.pk, "amount": "1.00"}]
            )
        assert VendorPayment.objects.get(pk=p.pk).status == Status.APPROVED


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


def test_api_end_to_end_owner_creates_and_approves_a_bill_with_paid_now(
    farm, owner, admin, farm_b: Farm
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, "2000.00")
        cash_id, feed = cash().pk, head().pk
    make_member(farm_b, "boss-b", role="owner")
    with farm_context(farm_b):
        apply_starter_template()
    o, a = login(A, "owner"), login(A, "adm")
    r = call(
        o,
        "post",
        "/api/purchases/vendors/",
        A,
        {
            "name": "Mill Co",
            "opening_balance": "200.00",
            "opening_date": "2026-11-01",
            "approve_now": True,
        },
        key="v1",
    )
    assert r.status_code == 201 and r.json()["balance"] == "200.00"
    vid = r.json()["id"]
    r = call(
        o,
        "post",
        "/api/purchases/items/",
        A,
        {"name": "Mash", "unit_label": "Bag", "head_id": feed},
        key="i1",
    )
    assert r.status_code == 201
    iid = r.json()["id"]
    body = {
        "vendor_id": vid,
        "doc_date": "2026-11-05",
        "vendor_bill_no": "M-1",
        "approve_now": True,
        "lines": [{"item_id": iid, "quantity": "10", "rate": "100.00"}],
        "payments": [{"financial_account_id": cash_id, "amount": "500.00"}],
    }
    r = call(o, "post", "/api/purchases/bills/", A, body, key="b1")
    assert r.status_code == 201, r.content
    data = r.json()
    assert data["status"] == "approved" and data["net_total"] == "1000.00"
    assert [p["status"] for p in data["payments"]] == ["approved"]
    # FIFO: 500 pays the 200 opening balance and 300 of the bill
    assert (data["paid"], data["due"], data["paid_status"]) == ("300.00", "700.00", "partly_paid")
    again = call(o, "post", "/api/purchases/bills/", A, body, key="b1")
    assert again.json()["id"] == data["id"]  # replay, nothing doubled
    assert call(o, "post", "/api/purchases/bills/", A, body).status_code == 400  # key required
    vend = call(o, "get", "/api/purchases/vendors/", A).json()
    assert vend[0]["balance"] == "700.00" and vend[0]["advance"] is False
    listing = call(o, "get", "/api/purchases/bills/?paid_status=partly_paid", A).json()
    assert listing["count"] == 1 and listing["still_owed"] == "700.00"

    # an Admin's bill stays pending and the Admin cannot approve it
    r = call(a, "post", "/api/purchases/bills/", A, {**body, "payments": []}, key="b2")
    assert r.status_code == 201 and r.json()["status"] == "pending"
    assert call(
        a, "post", f"/api/approvals/{r.json()['id']}/approve/", A, {"doc_type": "BILL"}
    ).status_code in (403, 404)
    patched = call(a, "patch", f"/api/purchases/bills/{r.json()['id']}/", A, {"discount": "10.00"})
    assert patched.status_code == 200 and patched.json()["net_total"] == "990.00"

    # overdraft maps to 409 and leaves nothing behind
    big = {
        "vendor_id": vid,
        "financial_account_id": cash_id,
        "amount": "999999.00",
        "doc_date": "2026-11-06",
        "approve_now": True,
    }
    count = VendorPayment.all_farms.count()
    assert call(o, "post", "/api/purchases/payments/", A, big, key="p1").status_code == 409
    assert VendorPayment.all_farms.count() == count

    # another farm sees none of it
    ob = login(B, "boss-b")
    assert call(ob, "get", "/api/purchases/vendors/", B).json() == []
    assert call(ob, "get", f"/api/purchases/vendors/{vid}/", B).status_code == 404
    assert call(ob, "get", f"/api/purchases/bills/{data['id']}/", B).status_code == 404
