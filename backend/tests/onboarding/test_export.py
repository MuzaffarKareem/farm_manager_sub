"""M10a: the per-farm export (SRS 19.5, FR-T18, FR-B3, 22.3 item 12)."""

from __future__ import annotations

import csv
import datetime
import io
import json
import zipfile
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client

from apps.accounts.models import Person
from apps.approvals import services as approvals
from apps.audit.models import AuditEvent
from apps.cash import services as cash
from apps.cash.models import FinancialAccount
from apps.farms.context import farm_context
from apps.farms.export import csv_safe, farm_models
from apps.farms.models import Farm, FarmProfile
from apps.farms.starter import apply_starter_template
from apps.masters.models import Customer
from apps.subscriptions import services as subs
from tests.accounts.helpers import A, B, custom_member, sign_in
from tests.conftest import make_farm, make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]


def farm_with_books(name: str, host: str, customer: str, cash_amount: str) -> tuple[Farm, Client]:
    farm = make_farm(name, host)
    with farm_context(farm):
        apply_starter_template()
    owner = make_member(farm, "owner1", role="owner")
    with farm_context(farm):
        Customer.objects.create(name=customer)
        farm_cash = FinancialAccount.objects.get(kind="farm_cash")
        doc = cash.create_opening_balance(
            actor=owner,
            financial_account_id=farm_cash.pk,
            amount=cash_amount,
            doc_date=datetime.date.today(),
        )
        approvals.approve(doc, actor=owner)
    return farm, sign_in(host, "owner1")


def fetch(c: Client, host: str) -> zipfile.ZipFile:
    r = c.get("/api/export/", HTTP_HOST=host)
    assert r.status_code == 200, r.content
    assert r["Content-Type"] == "application/zip" and "attachment" in r["Content-Disposition"]
    assert r["Cache-Control"] == "no-store"
    return zipfile.ZipFile(io.BytesIO(r.content))


def read(z: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(z.read(name).decode())))


def test_the_zip_holds_every_table_the_json_and_a_balanced_trial_balance() -> None:
    farm, owner = farm_with_books("Alpha", A, "Ali Traders", "5000.00")
    z = fetch(owner, A)
    names = set(z.namelist())
    assert {"data.json", "trial_balance.csv", "balances.csv", "README.txt"} <= names
    tables = {n for n in names if n.startswith("tables/")}
    assert len(tables) == len(farm_models())
    with farm_context(farm):
        expected_customers = Customer.objects.count()
        entries = __import__(
            "apps.ledger.models", fromlist=["JournalEntry"]
        ).JournalEntry.objects.count()
    assert len(read(z, "tables/masters_customer.csv")) == expected_customers
    assert len(read(z, "tables/ledger_journalentry.csv")) == entries >= 1
    data = json.loads(z.read("data.json"))
    assert {c["name"] for c in data["masters_customer"]} >= {"Ali Traders", "Walk-in customer"}
    tb = read(z, "trial_balance.csv")
    total = tb[-1]
    assert total["account"] == "Total" and total["debit"] == total["credit"] == "5000.00"
    bal = {(r["kind"], r["name"]): r["balance"] for r in read(z, "balances.csv")}
    assert bal[("money held", "Farm Cash")] == "5000.00"
    assert bal[("customer owes", "Ali Traders")] == "0.00"
    with farm_context(farm):
        ev = AuditEvent.objects.get(action="export.created")
        assert ev.after["balanced"] is True and ev.after["rows"] > 10


def test_a_farms_export_never_holds_another_farms_rows() -> None:
    """FR-T18 / 22.3 item 12."""
    fa, owner_a = farm_with_books("Alpha", A, "Alpha Only Customer", "1111.00")
    fb, owner_b = farm_with_books("Bravo", B, "Bravo Only Customer", "2222.00")
    za, zb = fetch(owner_a, A), fetch(owner_b, B)
    text_a = "".join(za.read(n).decode(errors="replace") for n in za.namelist())
    text_b = "".join(zb.read(n).decode(errors="replace") for n in zb.namelist())
    assert "Alpha Only Customer" in text_a and "Bravo" not in text_a and "2222.00" not in text_a
    assert "Bravo Only Customer" in text_b and "Alpha" not in text_b and "1111.00" not in text_b
    assert read(za, "tables/farms_farmprofile.csv")[0]["farm_id"] == str(fa.pk)
    for row_set in ("accounts_membership", "ledger_account", "masters_customer"):
        assert {r["farm_id"] for r in read(za, f"tables/{row_set}.csv")} == {str(fa.pk)}


def test_no_secret_is_ever_in_the_export() -> None:
    _, owner = farm_with_books("Alpha", A, "Ali", "10.00")
    z = fetch(owner, A)
    names = z.namelist()
    assert not any("idempotency" in n or "signinfailure" in n for n in names)
    blob = "".join(z.read(n).decode(errors="replace") for n in names)
    for marker in ("pbkdf2_sha256", "argon2", "bcrypt", "code_hash", "password"):
        assert marker not in blob, marker


def test_formula_text_is_defused_and_numbers_are_left_alone() -> None:
    assert csv_safe("=1+1") == "'=1+1" and csv_safe("@SUM(A1)") == "'@SUM(A1)"
    assert csv_safe("+9") == "'+9" and csv_safe("-cmd") == "'-cmd"
    assert csv_safe(Decimal("-5.00")) == Decimal("-5.00") and csv_safe(-3) == -3
    assert csv_safe("Ali") == "Ali" and csv_safe(None) is None
    farm, owner = farm_with_books("Alpha", A, '=HYPERLINK("http://x")', "10.00")
    z = fetch(owner, A)
    names = [r["name"] for r in read(z, "tables/masters_customer.csv")]
    assert '\'=HYPERLINK("http://x")' in names


def test_the_logo_travels_with_the_export() -> None:
    farm, owner = farm_with_books("Alpha", A, "Ali", "10.00")
    with farm_context(farm):
        p = FarmProfile.objects.get()
        p.logo, p.logo_type = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20, "png"
        p.save()
    z = fetch(owner, A)
    assert z.read("logo.png").startswith(b"\x89PNG")
    assert "logo" not in read(z, "tables/farms_farmprofile.csv")[0]  # bytes are not in the CSV


@pytest.mark.parametrize("state", ["suspended", "cancelled"])
def test_export_works_when_the_farm_is_read_only(state: str) -> None:
    farm, owner = farm_with_books("Alpha", A, "Ali", "10.00")
    op = Person.objects.create_operator("ops1", "operator-long-pass-1")
    if state == "suspended":
        subs.operator_suspend(farm, actor=op)
    else:
        subs.cancel(farm, actor=op)
    assert owner.get("/api/auth/me/", HTTP_HOST=A).json()["subscription"]["state"] == state
    assert fetch(owner, A).read("README.txt")
    assert owner.post("/api/masters/customers/", {"name": "x"}, HTTP_HOST=A).status_code == 403


def test_who_may_export() -> None:
    farm, _ = farm_with_books("Alpha", A, "Ali", "10.00")
    make_member(farm, "admin1", role="admin")
    custom_member(farm, "exporter", ["data.export"])
    custom_member(farm, "viewer", ["masters.view"])
    assert sign_in(A, "admin1").get("/api/export/", HTTP_HOST=A).status_code == 403  # Owner only
    assert sign_in(A, "viewer").get("/api/export/", HTTP_HOST=A).status_code == 403
    assert sign_in(A, "exporter").get("/api/export/", HTTP_HOST=A).status_code == 200  # grantable
    assert Client().get("/api/export/", HTTP_HOST=A).status_code in (401, 403)


def test_the_platform_address_has_no_export_and_the_console_cannot_read_farm_data() -> None:
    Person.objects.create_operator("ops1", "operator-long-pass-1")
    c = Client()
    c.post(
        "/api/platform/login/",
        json.dumps({"login_name": "ops1", "password": "operator-long-pass-1"}),
        content_type="application/json",
        HTTP_HOST="platform.localhost",
    )
    assert c.get("/api/export/", HTTP_HOST="platform.localhost").status_code == 404
    assert c.get("/api/platform/export/", HTTP_HOST="platform.localhost").status_code == 404


def test_data_json_is_valid_for_an_empty_new_farm() -> None:
    from apps.onboarding.provisioning import provision_farm

    made = provision_farm(
        name="Fresh Farm",
        address="freshfarm",
        owner_username="boss1",
        owner_password="a-long-first-password-7",
    )
    c = Client()
    c.post(
        "/api/auth/login/",
        json.dumps({"username": "boss1", "password": "a-long-first-password-7"}),
        content_type="application/json",
        HTTP_HOST=made.host,
    )
    assert (
        c.get("/api/export/", HTTP_HOST=made.host).status_code == 403
    )  # must change password first
    c.post(
        "/api/auth/change-password/",
        json.dumps(
            {"current_password": "a-long-first-password-7", "new_password": "my-own-new-pass-42"}
        ),
        content_type="application/json",
        HTTP_HOST=made.host,
    )
    z = fetch(c, made.host)
    assert json.loads(z.read("data.json"))["ledger_journalentry"] == []
    assert read(z, "trial_balance.csv")[-1]["debit"] == "0.00"


def test_terms_and_privacy_are_served_as_plain_text_when_files_exist(
    settings: Any, tmp_path: Any
) -> None:
    make_farm("Alpha", A)
    settings.LEGAL_DIR = str(tmp_path)
    c = Client()
    assert c.get("/api/auth/legal/", HTTP_HOST=A).json() == {"terms": None, "privacy": None}
    (tmp_path / "terms.txt").write_text("Be kind. <script>x</script>", encoding="utf-8")
    (tmp_path / "privacy.txt").write_bytes(b"x" * 60_000)  # too big: ignored
    data = c.get("/api/auth/legal/", HTTP_HOST=A).json()
    assert data == {"terms": "Be kind. <script>x</script>", "privacy": None}
    assert c.get("/api/auth/legal/", HTTP_HOST=A)["Content-Type"].startswith("application/json")
