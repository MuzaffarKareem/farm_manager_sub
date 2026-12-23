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
from tests.reports.helpers import D1, D2, egg, invoice, pay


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


def ok(doc, owner):  # type: ignore[no-untyped-def]
    return approvals.approve(doc, actor=owner)


@pytest.fixture
def money_world(farm: Farm, owner, admin):  # type: ignore[no-untyped-def]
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
