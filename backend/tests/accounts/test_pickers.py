"""Decision 3: a create code unlocks picker lists of names and ids only; figures need ``.view``."""

from __future__ import annotations

import pytest

from apps.expenses.models import ExpenseHead
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.masters.models import Customer
from apps.partners.models import Partner
from apps.purchases.models import PurchaseItem, Vendor
from tests.accounts.helpers import A, custom_member, sign_in
from tests.accounts.test_matrix import ANY
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
PICKERS = {r: codes for r, codes in ANY.items() if r.startswith("api/pickers/")}
SAFE_KEYS = {"id", "name", "kind", "is_walk_in"}
FIGURES = {"balance", "credit", "credit_limit", "over_limit", "total", "notes", "default_box_rate"}


@pytest.fixture
def world(farm_a: Farm) -> Farm:
    make_member(farm_a, "owner", role="owner")
    with farm_context(farm_a):
        apply_starter_template()
        Customer.objects.create(name="Walk-in Zed", credit_limit="500.00", notes="slow payer")
        Vendor.objects.create(name="Feed Co")
        head = ExpenseHead.objects.first()
        PurchaseItem.objects.create(name="Layer feed", unit_label="Bag", head=head)
        Partner.objects.create(name="Ali")
        Partner.objects.create(name="Gone", is_active=False)
    return farm_a


def test_every_unlocking_code_gets_names_only(world: Farm) -> None:
    for code in sorted({c for codes in PICKERS.values() for c in codes}):
        custom_member(world, f"u-{code.replace('.', '-')}", [code])
    failures: list[str] = []
    for route, codes in PICKERS.items():
        url = "/" + route
        for code in sorted({c for c in PICKERS_ALL if c not in ("users.view",)}):
            client = sign_in(A, f"u-{code.replace('.', '-')}")
            got = client.get(url, HTTP_HOST=A)
            if code in codes:
                if got.status_code != 200:
                    failures.append(f"{code} should open {url}, got {got.status_code}")
                    continue
                for row in got.json():
                    stray = set(row) - SAFE_KEYS
                    if stray or set(row) & FIGURES:
                        failures.append(f"{url} shows {sorted(stray)}")
            elif got.status_code != 403:
                failures.append(f"{code} must not open {url}, got {got.status_code}")
    assert not failures, "\n".join(failures)


PICKERS_ALL = {c for codes in PICKERS.values() for c in codes}


def test_pickers_list_active_rows_only(world: Farm) -> None:
    owner = sign_in(A, "owner")
    names = [r["name"] for r in owner.get("/api/pickers/partners/", HTTP_HOST=A).json()]
    assert names == ["Ali"]  # "Gone" is deactivated
    customers = owner.get("/api/pickers/customers/", HTTP_HOST=A).json()
    assert any(c["name"] == "Walk-in Zed" for c in customers)
    assert all(set(c) == {"id", "name", "is_walk_in"} for c in customers)


def test_a_create_code_does_not_open_the_full_lists(world: Farm) -> None:
    custom_member(world, "entry", ["sales.create", "payments.create"])
    entry = sign_in(A, "entry")
    assert entry.get("/api/pickers/customers/", HTTP_HOST=A).status_code == 200
    for url in ("/api/masters/customers/", "/api/cash/accounts/", "/api/sales/invoices/"):
        assert entry.get(url, HTTP_HOST=A).status_code == 403, url
