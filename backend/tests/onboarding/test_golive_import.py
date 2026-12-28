"""M9e: the go-live checklist worked out from the farm's data, CSV import (check then
all-or-nothing import), and the acceptance: a new farm reaches Balanced using only the steps."""

from __future__ import annotations

import json
from typing import Any

import pytest
from django.test import Client

from apps.approvals import services as approvals
from apps.audit.models import AuditEvent
from apps.cash import services as cash
from apps.cash.models import FinancialAccount
from apps.farms.context import farm_context
from apps.masters.models import Customer
from apps.onboarding import csv_import
from apps.onboarding.provisioning import provision_farm
from apps.partners import services as partners
from apps.purchases.models import PurchaseItem, Vendor, VendorOpeningBalance
from apps.sales.models import CustomerOpeningBalance
from tests.accounts.helpers import A, sign_in
from tests.conftest import make_farm, make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]

FIRST = "a-long-first-password-7"
NEW = "my-own-new-pass-42"


def post(c: Client, url: str, data: Any, host: str) -> Any:
    return c.post(url, json.dumps(data), content_type="application/json", HTTP_HOST=host)


def new_farm_owner() -> tuple[Any, Client, Any]:
    made = provision_farm(
        name="Fresh Farm", address="freshfarm", owner_username="boss1", owner_password=FIRST
    )
    c = Client()
    post(c, "/api/auth/login/", {"username": "boss1", "password": FIRST}, made.host)
    ok = post(
        c, "/api/auth/change-password/", {"current_password": FIRST, "new_password": NEW}, made.host
    )
    assert ok.status_code == 200
    from apps.accounts.models import Membership

    with farm_context(made.farm):
        owner = Membership.objects.get().person
    return made, c, owner


def items(c: Client, host: str) -> dict[str, dict[str, Any]]:
    out = c.get("/api/onboarding/checklist/", HTTP_HOST=host).json()
    return {i["key"]: i for i in out["items"]} | {"_ready": out["ready"]}  # type: ignore[dict-item]


# --- checklist ----------------------------------------------------------------------------------


def test_a_new_farm_starts_with_three_open_steps_and_a_balanced_empty_ledger() -> None:
    made, c, _ = new_farm_owner()
    s = items(c, made.host)
    assert [s[k]["done"] for k in ("money", "partners", "people", "balanced")] == [
        False,
        False,
        False,
        True,
    ]
    assert "No approved opening balance for: Farm Cash" in s["money"]["detail"]
    assert "nothing posted yet" in s["balanced"]["detail"] and s["_ready"] is False


def test_skipping_marks_steps_not_needed_is_audited_and_undoable() -> None:
    made, c, _ = new_farm_owner()
    for key in ("money", "partners", "people"):
        assert (
            post(c, "/api/onboarding/checklist/skip/", {"key": key}, made.host).status_code == 200
        )
    s = items(c, made.host)
    assert s["_ready"] is True and s["money"]["skipped"] is True
    with farm_context(made.farm):
        assert AuditEvent.objects.filter(action="golive.skip").count() == 3
    undo = post(c, "/api/onboarding/checklist/skip/", {"key": "money", "skipped": False}, made.host)
    assert undo.json()["ready"] is False
    assert (
        post(c, "/api/onboarding/checklist/skip/", {"key": "balanced"}, made.host).status_code
        == 400
    )
    assert (
        post(c, "/api/onboarding/checklist/skip/", {"key": "nonsense"}, made.host).status_code
        == 400
    )


def test_only_the_owner_sees_the_checklist() -> None:
    farm = make_farm("F", A)
    make_member(farm, "admin1", role="admin")
    admin = sign_in(A, "admin1")
    assert admin.get("/api/onboarding/checklist/", HTTP_HOST=A).status_code == 403
    assert post(admin, "/api/onboarding/checklist/skip/", {"key": "money"}, A).status_code == 403


def test_a_new_farm_reaches_balanced_using_only_the_checklist_steps() -> None:
    """M9 acceptance."""
    made, c, owner = new_farm_owner()
    host = made.host
    with farm_context(made.farm):
        # step 1: an opening balance for Farm Cash and a new bank account
        farm_cash = FinancialAccount.objects.get(kind="farm_cash")
        bank = cash.add_bank_account(actor=owner, name="HBL")
        import datetime

        today = datetime.date.today()
        for acct, amount in ((farm_cash, "5000.00"), (bank, "25000.00")):
            doc = cash.create_opening_balance(
                actor=owner, financial_account_id=acct.pk, amount=amount, doc_date=today
            )
            assert doc.status == "pending"
            approvals.approve(doc, actor=owner)
        # step 2: a partner
        partners.create_partner(actor=owner, name="Amir")
    s = items(c, host)
    assert s["money"]["done"] and s["partners"]["done"] and not s["people"]["done"]
    # step 3: customers and vendors, with opening balances, by CSV
    cust = post(
        c,
        "/api/onboarding/import/",
        {"kind": "customers", "csv": "name,opening_balance\nAli Traders,1200.00\nBilal Shop,\n"},
        host,
    )
    vend = post(
        c,
        "/api/onboarding/import/",
        {"kind": "vendors", "csv": "name,opening_balance\nFeed Mill,3000.50\n"},
        host,
    )
    assert cust.json()["saved"] and vend.json()["saved"], (cust.content, vend.content)
    with farm_context(made.farm):
        for doc in list(CustomerOpeningBalance.objects.all()) + list(
            VendorOpeningBalance.objects.all()
        ):
            assert doc.status == "pending"  # imported balances wait for the Owner, as any entry
            approvals.approve(doc, actor=owner)
    s = items(c, host)
    assert all(s[k]["done"] for k in ("money", "partners", "people", "balanced")), s
    assert s["_ready"] is True
    assert s["balanced"]["detail"] == "Balanced."  # real postings, not an empty ledger
    tb = c.get("/api/reports/trial-balance/", HTTP_HOST=host).json()
    assert tb["balanced"] is True and tb["rows"]


# --- CSV import ---------------------------------------------------------------------------------


@pytest.fixture
def farm_owner() -> tuple[Any, Any]:
    made, _, owner = new_farm_owner()
    return made, owner


def run_check(kind: str, text: str, owner: Any, save: bool = False) -> dict[str, Any]:
    import datetime

    fn = csv_import.run if save else csv_import.check
    return fn(kind, text, owner, datetime.date(2026, 12, 1))


def test_check_saves_nothing_and_import_saves_everything(farm_owner: tuple[Any, Any]) -> None:
    made, owner = farm_owner
    text = "name,phone,credit_limit,opening_balance\nAli,0300,500,100.00\nBilal,,,\n"
    with farm_context(made.farm):
        before = Customer.objects.count()
        checked = run_check("customers", text, owner)
        assert checked["ok"] and checked["new"] == 2 and checked["saved"] is False
        assert Customer.objects.count() == before and CustomerOpeningBalance.objects.count() == 0
        assert not AuditEvent.objects.filter(action="customer.created").exists()
        done = run_check("customers", text, owner, save=True)
        assert done["saved"] and Customer.objects.count() == before + 2
        assert CustomerOpeningBalance.objects.get().amount == 100
        assert AuditEvent.objects.filter(action="customer.created").count() == 2


def test_one_bad_row_means_nothing_is_imported_and_every_problem_is_listed(
    farm_owner: tuple[Any, Any],
) -> None:
    made, owner = farm_owner
    text = (
        "name,credit_limit,opening_balance\nGood One,100,\n,5,\nBad Limit,abc,\n"
        "Bad Balance,,-5\nGood Two,,10\nGood One,,\n"
    )
    with farm_context(made.farm):
        before = Customer.objects.count()
        out = run_check("customers", text, owner, save=True)
        assert out["saved"] is False and out["ok"] is False
        rows = {p["row"]: p["message"] for p in out["problems"]}
        assert set(rows) == {3, 4, 5, 7}, rows
        assert "empty" in rows[3] and "appears twice" in rows[7]
        assert Customer.objects.count() == before and CustomerOpeningBalance.objects.count() == 0


def test_names_that_exist_are_reported_not_duplicated(farm_owner: tuple[Any, Any]) -> None:
    made, owner = farm_owner
    with farm_context(made.farm):
        run_check("vendors", "name\nFeed Mill\n", owner, save=True)
        out = run_check("vendors", "name\nfeed mill\nSeed Co\n", owner, save=True)
        assert out["skipped_existing"] == ["feed mill"] and out["new"] == 1 and out["saved"]
        assert Vendor.objects.filter(name__iexact="feed mill").count() == 1


def test_purchase_items_use_the_heads_by_name(farm_owner: tuple[Any, Any]) -> None:
    made, owner = farm_owner
    with farm_context(made.farm):
        ok = run_check(
            "purchase_items", "name,unit,head,default_rate\nMaize,kg,Feed,85.50\n", owner, save=True
        )
        assert ok["saved"] and PurchaseItem.objects.get().default_rate == 85.5
        bad = run_check(
            "purchase_items", "name,unit,head\nSalt,kg,No Such Head\n", owner, save=True
        )
        assert not bad["saved"] and "no expense head" in bad["problems"][0]["message"].lower()


def test_formula_characters_are_stripped_from_text(farm_owner: tuple[Any, Any]) -> None:
    made, owner = farm_owner
    text = 'name,address\n"=HYPERLINK(""http://x"")",+1 street\n@SUM(1),-cmd|calc\n'
    with farm_context(made.farm):
        out = run_check("customers", text, owner, save=True)
        assert out["saved"]
        names = sorted(Customer.objects.filter(is_walk_in=False).values_list("name", flat=True))
        assert names == ['HYPERLINK("http://x")', "SUM(1)"]
        assert all(
            a[0] not in "=+-@"
            for a in Customer.objects.filter(is_walk_in=False).values_list("address", flat=True)
            if a
        )


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "empty"),
        ("name\n", "no rows"),
        ("phone\n123\n", "Missing column"),
        ("name,secret\nA,b\n", "Unknown column"),
        ("name,name\nA,B\n", "repeated"),
        ("name\n" + "A\n" * 0 + "".join(f"C{i}\n" for i in range(2001)), "2000"),
        ("name\n" + "x" * 1_000_001, "1 MB"),
    ],
)
def test_unreadable_files_are_refused_up_front(
    text: str, message: str, farm_owner: tuple[Any, Any]
) -> None:
    made, owner = farm_owner
    with farm_context(made.farm), pytest.raises(csv_import.ImportRefused, match=f"(?i){message}"):
        run_check("customers", text, owner)


def test_exactly_2000_rows_and_a_bom_are_accepted(farm_owner: tuple[Any, Any]) -> None:
    made, owner = farm_owner
    text = "\ufeffname\n" + "".join(f"Cust {i}\n" for i in range(2000))
    with farm_context(made.farm):
        assert run_check("customers", text, owner)["new"] == 2000


def test_import_api_checks_permissions_and_shows_problems() -> None:
    made, c, _ = new_farm_owner()
    host = made.host
    r = post(c, "/api/onboarding/import/check/", {"kind": "customers", "csv": "name\nA\nA\n"}, host)
    assert r.status_code == 200 and not r.json()["ok"]
    assert (
        post(c, "/api/onboarding/import/", {"kind": "bogus", "csv": "x"}, host).status_code == 400
    )
    assert (
        post(c, "/api/onboarding/import/", {"kind": "customers", "csv": ""}, host).status_code
        == 400
    )
    samples = c.get("/api/onboarding/import/samples/", HTTP_HOST=host).json()
    assert samples["customers"].startswith("name,")
    from apps.accounts.models import Membership

    farm = made.farm
    from tests.accounts.helpers import custom_member

    custom_member(farm, "viewer1", ["masters.view"])
    viewer = sign_in(host, "viewer1")
    assert (
        post(
            viewer, "/api/onboarding/import/check/", {"kind": "customers", "csv": "name\nA\n"}, host
        ).status_code
        == 403
    )
    assert (
        post(
            viewer, "/api/onboarding/import/", {"kind": "customers", "csv": "name\nA\n"}, host
        ).status_code
        == 403
    )
    _ = Membership
