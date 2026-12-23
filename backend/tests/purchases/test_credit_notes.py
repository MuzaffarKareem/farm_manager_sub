"""VCN (FR-V7), its place in vendor FIFO (FR-V8) and the vendor statement (FR-V9)."""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest

from apps.approvals import services as approvals
from apps.approvals.models import Status
from apps.approvals.services import NotOwner
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.purchases import selectors as buy
from apps.purchases import services
from apps.purchases.models import VendorCreditNote
from apps.purchases.services import PurchaseError
from tests.conftest import make_member
from tests.purchases.test_purchases import (
    DAY,
    A,
    B,
    bill,
    call,
    fund,
    head,
    item,
    login,
    pay,
    shape,
    vendor,
)

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
D = Decimal


def goods(actor, v, it, qty="2", rate="100.00", day=DAY):  # type: ignore[no-untyped-def]
    return services.create_credit_note(
        actor=actor,
        vendor_id=v.pk,
        doc_date=day,
        kind="goods",
        lines=[{"item_id": it.pk, "quantity": qty, "rate": rate}],
    )


def test_goods_note_debits_the_vendor_and_credits_the_items_expense_account(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v, feed = vendor(admin), item(admin)
        meds = item(admin, "Vaccine", "Medicine & Vaccines")
        approvals.approve(bill(admin, v, feed), actor=owner)  # owes 1000
        note = services.create_credit_note(
            actor=admin,
            vendor_id=v.pk,
            doc_date=DAY,
            kind="goods",
            lines=[
                {"item_id": feed.pk, "quantity": "2", "rate": "100.00"},
                {"item_id": meds.pk, "quantity": "1.50", "rate": "20.00"},
            ],
        )
        assert note.number == "VCN-20261105-001" and note.amount == D("230.00")
        done = approvals.approve(note, actor=owner)
        assert shape(done) == {
            ("2100", D("230.00"), D("0.00"), v.pk),
            ("5010", D("0.00"), D("200.00"), None),
            ("5020", D("0.00"), D("30.00"), None),
        }
        assert buy.vendor_balance(v.pk) == D("770.00")


def test_discount_note_credits_5800_and_takes_no_lines(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v, it = vendor(admin), item(admin)
        approvals.approve(bill(admin, v, it), actor=owner)
        note = services.create_credit_note(
            actor=admin, vendor_id=v.pk, doc_date=DAY, kind="discount", amount="75.00"
        )
        done = approvals.approve(note, actor=owner)
        assert shape(done) == {
            ("2100", D("75.00"), D("0.00"), v.pk),
            ("5800", D("0.00"), D("75.00"), None),
        }
        with pytest.raises(PurchaseError):
            services.create_credit_note(
                actor=admin,
                vendor_id=v.pk,
                doc_date=DAY,
                kind="discount",
                amount="5.00",
                lines=[{"item_id": it.pk, "quantity": "1", "rate": "5.00"}],
            )
        with pytest.raises(PurchaseError):
            services.create_credit_note(actor=admin, vendor_id=v.pk, doc_date=DAY, kind="other")
        with pytest.raises(PurchaseError):
            services.create_credit_note(actor=admin, vendor_id=v.pk, doc_date=DAY, kind="goods")


def test_credit_note_settles_the_oldest_debt_first_and_reversal_reopens_it(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, "5000.00")
        v, it = vendor(admin), item(admin)
        b1 = approvals.approve(bill(admin, v, it), actor=owner)
        b2 = approvals.approve(
            bill(admin, v, it, day=DAY + datetime.timedelta(days=1)), actor=owner
        )
        n = approvals.approve(goods(admin, v, it, "5", "100.00"), actor=owner)  # 500
        approvals.approve(pay(admin, v, "600.00"), actor=owner)  # 500 left on b1, 100 on b2
        s = buy.bill_settlement([v.pk])
        assert s[b1.pk]["paid_status"] == "paid" and s[b2.pk]["due"] == D("900.00")
        approvals.reverse(n, actor=owner, reason="vendor error")
        s = buy.bill_settlement([v.pk])
        assert s[b1.pk]["due"] == D("400.00") and buy.vendor_balance(v.pk) == D("1400.00")


def test_credit_note_beyond_the_debt_is_an_advance_and_pending_is_ignored(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v, it = vendor(admin), item(admin)
        approvals.approve(bill(admin, v, it, qty="1"), actor=owner)  # 100
        goods(admin, v, it, "3", "100.00")  # pending
        assert buy.vendor_advance(v.pk) == D("0.00")
        approvals.approve(VendorCreditNote.objects.get(), actor=owner)
        assert buy.vendor_balance(v.pk) == D("-200.00") and buy.vendor_advance(v.pk) == D("200.00")


def test_pending_note_edit_and_owner_only(farm, owner, admin) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        v, it = vendor(admin), item(admin)
        n = goods(admin, v, it)
        approvals.edit_pending(
            n, actor=admin, lines=[{"item_id": it.pk, "quantity": "4", "rate": "50.00"}]
        )
        n.refresh_from_db()
        assert n.amount == D("200.00")
        with pytest.raises(PurchaseError):
            approvals.edit_pending(n, actor=admin, amount="10.00")
        with pytest.raises(NotOwner):
            approvals.approve(n, actor=admin)
        approvals.approve(n, actor=owner)
        with pytest.raises(approvals.InvalidState):
            approvals.edit_pending(n, actor=admin, memo="late")
        n.refresh_from_db()
        assert n.status == Status.APPROVED


def test_vendor_statement_runs_credit_positive_with_every_document_and_reversal(
    farm, owner, admin
) -> None:  # type: ignore[no-untyped-def]
    with farm_context(farm):
        fund(owner, "5000.00")
        v, it = vendor(admin), item(admin)
        services.create_opening_balance(
            actor=admin, vendor_id=v.pk, amount="300.00", doc_date=DAY - datetime.timedelta(days=30)
        )
        approvals.approve(services.VendorOpeningBalance.objects.get(), actor=owner)
        approvals.approve(bill(admin, v, it), actor=owner)
        approvals.approve(goods(admin, v, it), actor=owner)
        p = approvals.approve(pay(admin, v, "400.00"), actor=owner)
        approvals.reverse(p, actor=owner, reason="bounced")
        full = buy.vendor_statement(v.pk, None, None)
        assert [r["balance"] for r in full["rows"]] == [  # type: ignore[attr-defined, union-attr]
            "300.00",
            "1300.00",
            "1100.00",
            "700.00",
            "1100.00",
        ]  # type: ignore[attr-defined]
        assert full["closing"] == "1100.00"
        assert full["rows"][-1]["is_reversal"] is True  # type: ignore[index]
        window = buy.vendor_statement(v.pk, DAY, DAY)
        assert window["opening"] == "300.00" and window["closing"] == "1100.00"


def test_api_credit_notes_and_statement_and_other_farm_sees_nothing(
    farm, owner, admin, farm_b: Farm
) -> None:  # type: ignore[no-untyped-def]
    from apps.farms.starter import apply_starter_template

    with farm_context(farm):
        feed = head().pk
    make_member(farm_b, "boss-b", role="owner")
    with farm_context(farm_b):
        apply_starter_template()
    o, a = login(A, "owner"), login(A, "adm")
    vid = call(o, "post", "/api/purchases/vendors/", A, {"name": "Mill"}, key="v").json()["id"]
    iid = call(
        o,
        "post",
        "/api/purchases/items/",
        A,
        {"name": "Mash", "unit_label": "Bag", "head_id": feed},
        key="i",
    ).json()["id"]
    call(
        o,
        "post",
        "/api/purchases/bills/",
        A,
        {
            "vendor_id": vid,
            "doc_date": "2026-11-05",
            "approve_now": True,
            "lines": [{"item_id": iid, "quantity": "10", "rate": "100.00"}],
        },
        key="b",
    )
    r = call(
        o,
        "post",
        "/api/purchases/credit-notes/",
        A,
        {
            "vendor_id": vid,
            "doc_date": "2026-11-06",
            "kind": "goods",
            "approve_now": True,
            "lines": [{"item_id": iid, "quantity": "1", "rate": "100.00"}],
        },
        key="n",
    )
    assert (
        r.status_code == 201
        and r.json()["status"] == "approved"
        and r.json()["lines"][0]["item"] == "Mash"
    )
    assert (
        call(
            o,
            "post",
            "/api/purchases/credit-notes/",
            A,
            {"vendor_id": vid, "doc_date": "2026-11-06", "kind": "goods"},
            key="n2",
        ).status_code
        == 400
    )
    pend = call(
        a,
        "post",
        "/api/purchases/credit-notes/",
        A,
        {"vendor_id": vid, "doc_date": "2026-11-07", "kind": "discount", "amount": "20.00"},
        key="n3",
    )
    assert pend.status_code == 201 and pend.json()["status"] == "pending"
    assert (
        call(
            a, "patch", f"/api/purchases/credit-notes/{pend.json()['id']}/", A, {"amount": "25.00"}
        ).json()["amount"]
        == "25.00"
    )
    st = call(
        o, "get", f"/api/purchases/vendors/{vid}/statement/?from=2026-11-01&to=2026-11-30", A
    ).json()
    assert (
        st["closing"] == "900.00" and len(st["rows"]) == 2 and st["vendor"]["balance"] == "900.00"
    )
    ob = login(B, "boss-b")
    assert call(ob, "get", f"/api/purchases/vendors/{vid}/statement/", B).status_code == 404
    assert call(ob, "get", "/api/purchases/credit-notes/", B).json()["rows"] == []
