"""Role-by-route matrix (FR-U-16, SRS 22.4) and the guard that no route is left unguarded.

``EXPECTED`` is typed by hand from SRS 17.4 and Appendix A. It is NOT derived from the views, so
a route guarded with the wrong code, or a route added later with no guard, fails here.
Every role then calls every route and the answer (allowed or 403) is compared with the table.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver

from apps.accounts.codes import MODULES, OWNER_ONLY, VIEW_CODES
from apps.accounts.models import Membership, Person, Role, RolePermission
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
HOST = "farm-a.localhost"
PASSWORD = "correct-horse-1"
UNGUARDED = ("health/", "api/auth/")  # public or session routes, tested with sign-in

# route -> (code for reading, code for any other method or None for read-only routes)
EXPECTED: dict[str, tuple[str, str | None]] = {
    "api/approvals/<str:doc_type>/<int:pk>/<str:action>/": ("approvals.decide", None),
    "api/branding/": ("settings.branding", None),
    "api/export/": ("data.export", None),
    "api/onboarding/checklist/": ("users.manage", None),
    "api/onboarding/checklist/skip/": ("users.manage", None),
    "api/onboarding/domain/": ("settings.branding", None),
    "api/onboarding/import/check/": ("masters.view", None),
    "api/onboarding/import/": ("masters.view", "masters.change"),
    "api/onboarding/import/samples/": ("masters.view", None),
    "api/ledger/accounts/": ("ledger.view", None),
    "api/ledger/trial-balance/": ("ledger.view", None),
    # lists: customers, vendors, purchase items, items, categories, expense heads, accounts
    "api/masters/units/": ("masters.view", None),
    "api/masters/customers/": ("masters.view", "masters.change"),
    "api/masters/customers/<int:pk>/": ("masters.view", "masters.change"),
    "api/masters/customers/<int:pk>/statement/": ("reports.view", None),
    "api/masters/customers/<int:pk>/<str:action>/": ("masters.change", None),
    "api/masters/categories/": ("masters.view", "masters.change"),
    "api/masters/items/": ("masters.view", "masters.change"),
    "api/masters/items/<int:pk>/": ("masters.change", None),
    "api/masters/items/<int:pk>/<str:action>/": ("masters.change", None),
    "api/cash/accounts/": ("masters.view", "masters.change"),
    "api/cash/accounts/<int:pk>/statement/": ("cash.view", None),
    "api/cash/accounts/<int:pk>/<str:action>/": ("masters.change", None),
    "api/expenses/heads/": ("masters.view", "masters.change"),
    "api/expenses/heads/<int:pk>/<str:action>/": ("masters.change", None),
    "api/purchases/vendors/": ("masters.view", "masters.change"),
    "api/purchases/vendors/<int:pk>/": ("masters.view", "masters.change"),
    "api/purchases/vendors/<int:pk>/statement/": ("reports.view", None),
    "api/purchases/vendors/<int:pk>/<str:action>/": ("masters.change", None),
    "api/purchases/items/": ("masters.view", "masters.change"),
    "api/purchases/items/<int:pk>/": ("masters.view", "masters.change"),
    "api/purchases/items/<int:pk>/<str:action>/": ("masters.change", None),
    # documents: view, create (includes editing while pending)
    "api/cash/opening-balances/": ("cash.view", "cash.create"),
    "api/cash/opening-balances/<int:pk>/": ("cash.view", "cash.create"),
    "api/cash/transfers/": ("cash.view", "cash.create"),
    "api/cash/transfers/<int:pk>/": ("cash.view", "cash.create"),
    "api/cash/adjustments/": ("cash.view", "cash.create"),
    "api/cash/adjustments/<int:pk>/": ("cash.view", "cash.create"),
    "api/cash/counts/": ("cash.view", "cash.create"),
    "api/cash/counts/<int:pk>/": ("cash.view", "cash.create"),
    "api/sales/invoices/": ("sales.view", "sales.create"),
    "api/sales/invoices/<int:pk>/": ("sales.view", "sales.create"),
    "api/sales/last-rates/": ("sales.create", None),
    "api/sales/opening-balances/": ("sales.view", "sales.create"),
    "api/payments/": ("payments.view", "payments.create"),
    "api/payments/<int:pk>/": ("payments.view", "payments.create"),
    "api/payments/preview/": ("payments.create", None),
    "api/payments/refunds/": ("payments.view", "payments.create"),
    "api/payments/refunds/<int:pk>/": ("payments.view", "payments.create"),
    "api/returns/": ("returns.view", "returns.create"),
    "api/returns/<int:pk>/": ("returns.view", "returns.create"),
    "api/returns/returnable/": ("returns.create", None),
    "api/purchases/opening-balances/": ("purchases.view", "purchases.create"),
    "api/purchases/opening-balances/<int:pk>/": ("purchases.view", "purchases.create"),
    "api/purchases/bills/": ("purchases.view", "purchases.create"),
    "api/purchases/bills/<int:pk>/": ("purchases.view", "purchases.create"),
    "api/purchases/credit-notes/": ("purchases.view", "purchases.create"),
    "api/purchases/credit-notes/<int:pk>/": ("purchases.view", "purchases.create"),
    "api/purchases/payments/": ("purchases.view", "purchases.create"),
    "api/purchases/payments/<int:pk>/": ("purchases.view", "purchases.create"),
    "api/expenses/totals/": ("expenses.view", None),
    "api/expenses/expenses/": ("expenses.view", "expenses.create"),
    "api/expenses/expenses/<int:pk>/": ("expenses.view", "expenses.create"),
    "api/expenses/reimbursements/": ("expenses.view", "expenses.create"),
    "api/expenses/reimbursements/<int:pk>/": ("expenses.view", "expenses.create"),
    "api/expenses/money-in/": ("expenses.view", "expenses.create"),
    "api/expenses/money-in/<int:pk>/": ("expenses.view", "expenses.create"),
    "api/partners/": ("partners.view", "partners.create"),
    "api/partners/<int:pk>/": ("partners.view", "partners.create"),
    "api/partners/<int:pk>/statement/": ("partners.view", None),
    "api/partners/<int:pk>/settle-custody/": ("partners.create", None),
    "api/partners/<int:pk>/<str:action>/": ("partners.create", None),
    "api/partners/shares/": ("partners.view", "partners.create"),
    "api/partners/suggest-split/": ("partners.view", None),
    "api/partners/withdrawals/": ("partners.view", "partners.create"),
    "api/partners/withdrawals/<int:pk>/": ("partners.view", "partners.create"),
    # profit allocation: view, but only the Owner creates (17.4)
    "api/partners/allocations/": ("partners.view", "partners.allocate_profit"),
    "api/partners/allocations/<int:pk>/": ("partners.view", "partners.allocate_profit"),
    "api/reports/carry-over/": ("reports.view", "reports.carry_over_edit"),
}
for _name in (
    "daily-sales eggs-by-category average-rate sales-by-customer payments-received cash-book "
    "trial-balance money-check day-summary receivables-aging payables-aging partner-balances "
    "expense-detail monthly-summary income-expenses cost-per-box dashboard"
).split():
    EXPECTED[f"api/reports/{_name}/"] = ("reports.view", None)
EXPECTED.update(
    {
        "api/users/": ("users.view", "users.manage"),
        "api/users/ownership/": ("users.manage", None),
        "api/users/<int:pk>/": ("users.view", "users.manage"),
        "api/users/<int:pk>/reset-password/": ("users.manage", None),
        "api/users/<int:pk>/partner/": ("users.manage", None),
        "api/users/<int:pk>/<str:action>/": ("users.manage", None),
        "api/audit/": ("audit.view", None),
        "api/support/": ("users.manage", None),
        "api/subscription/": ("subscription.manage", None),
        "api/subscription/cancel/": ("subscription.manage", None),
        "api/subscription/keep/": ("subscription.manage", None),
        "api/subscription/plan/": ("subscription.manage", None),
        "api/support/allow/": ("users.manage", None),
        "api/support/end/": ("users.manage", None),
        "api/invitations/": ("users.view", "users.manage"),
        "api/invitations/<int:pk>/revoke/": ("users.manage", None),
        "api/roles/": ("users.view", "users.manage"),
        "api/roles/codes/": ("users.view", None),
        "api/roles/<int:pk>/": ("users.manage", None),
    }
)
QUEUE = "api/approvals/queue/"  # any view code; the answer is filtered by type (decision 4)
# Routes open to a person holding ANY of the codes (decision 3: create codes unlock pickers).
ANY: dict[str, set[str]] = {
    QUEUE: set(VIEW_CODES),
    "api/pickers/customers/": {"masters.view", "sales.create", "payments.create", "returns.create"},
    "api/pickers/items/": {"masters.view", "sales.create", "returns.create"},
    "api/pickers/accounts/": {
        "masters.view",
        "sales.create",
        "payments.create",
        "cash.create",
        "expenses.create",
        "partners.create",
        "purchases.create",
    },
    "api/pickers/vendors/": {"masters.view", "purchases.create"},
    "api/pickers/purchase-items/": {"masters.view", "purchases.create"},
    "api/pickers/heads/": {"masters.view", "expenses.create"},
    "api/pickers/partners/": {"partners.view", "partners.create", "expenses.create"},
}


def farm_routes() -> list[tuple[str, Any]]:
    found: list[tuple[str, Any]] = []

    def walk(patterns: Any, prefix: str) -> None:
        for p in patterns:
            if isinstance(p, URLResolver):
                walk(p.url_patterns, prefix + str(p.pattern))
            elif isinstance(p, URLPattern):
                found.append((prefix + str(p.pattern), p.callback))

    walk(get_resolver("config.urls_farm").url_patterns, "")
    return [(r, cb) for r, cb in found if not r.startswith(UNGUARDED)]


def _guard(callback: Any) -> Any:
    classes = list(callback.cls.permission_classes)
    assert len(classes) == 1, f"one HasPermission guard per route, got {classes}"
    return classes[0]


def test_every_route_has_a_guard_and_the_right_code() -> None:
    seen: set[str] = set()
    problems: list[str] = []
    for route, callback in farm_routes():
        guard = _guard(callback)
        if route in ANY:
            if getattr(guard, "any_codes", None) != frozenset(ANY[route]):
                problems.append(f"{route}: needs any of {sorted(ANY[route])}")
            seen.add(route)
            continue
        if not hasattr(guard, "view_code"):
            problems.append(f"{route}: no HasPermission guard ({guard.__name__})")
            continue
        seen.add(route)
        if route not in EXPECTED:
            problems.append(f"{route}: missing from the expected table")
            continue
        read, write = EXPECTED[route]
        if (guard.view_code, guard.write_code) != (read, write or read):
            problems.append(
                f"{route}: guard is {guard.view_code}/{guard.write_code}, "
                f"SRS table says {read}/{write or read}"
            )
    stale = (set(EXPECTED) | set(ANY)) - seen
    assert not problems, "\n".join(problems)
    assert not stale, f"table lists routes that do not exist: {sorted(stale)}"


def test_every_document_type_has_a_view_code_for_the_queue() -> None:
    from apps.accounts.codes import DOC_TYPE_VIEW_CODE
    from apps.approvals import registry

    real = set(registry.all_types()) - {"TST"}  # TST belongs to the test-only probe app
    assert real == set(DOC_TYPE_VIEW_CODE)


def test_owner_only_codes_are_never_in_the_ordinary_columns() -> None:
    """Appendix A: the Owner-only list is closed and 17.4 'Owner' cells map into it."""
    assert set(OWNER_ONLY) == {
        "approvals.decide",
        "partners.allocate_profit",
        "reports.carry_over_edit",
        "users.manage",
        "subscription.manage",
        "settings.branding",
    }
    for _label, view, create in MODULES:
        assert view not in OWNER_ONLY and create not in OWNER_ONLY


# --- the roles ----------------------------------------------------------------------------------


def sample_url(route: str) -> str:
    action = "approve" if route.startswith("api/approvals") else "activate"
    url = route.replace("<int:pk>", "1").replace("<str:doc_type>", "INV")
    url = url.replace("<str:action>", action)
    assert "<" not in url, url
    return "/" + url


def login(username: str) -> Client:
    client = Client()
    response = client.post(
        "/api/auth/login/",
        {"username": username, "password": PASSWORD},
        content_type="application/json",
        HTTP_HOST=HOST,
    )
    assert response.status_code == 200, response.content
    client.raise_request_exception = False
    return client


def call(client: Client, method: str, url: str) -> int:
    fn = getattr(client, method)
    if method == "get":
        return fn(url, HTTP_HOST=HOST).status_code  # type: ignore[no-any-return]
    return fn(url, {}, content_type="application/json", HTTP_HOST=HOST).status_code  # type: ignore[no-any-return]


def methods_of(callback: Any) -> list[str]:
    return [m for m in ("get", "post", "put", "patch", "delete") if hasattr(callback.cls, m)]


@pytest.fixture
def people(farm_a: Farm) -> dict[str, set[str] | None]:
    """username -> codes ticked (None for the built-in roles). Built once per test."""
    kinds: dict[str, set[str] | None] = {"owner": None, "admin": None}
    make_member(farm_a, "owner", role="owner")
    make_member(farm_a, "admin", role="admin")
    with farm_context(farm_a):
        apply_starter_template()
    custom: dict[str, set[str]] = {"viewer": set(VIEW_CODES), "nothing": set()}
    custom["entry"] = {"sales.create", "payments.create"}
    custom["usersview"] = {"users.view"}
    for label, view, create in MODULES:
        custom["only-" + re.sub(r"\W+", "-", label.lower())[:30]] = {view, create or view}
    for name, codes in custom.items():
        with farm_context(farm_a):
            role = Role.objects.create(name=name)
            for code in sorted(codes):
                RolePermission.objects.create(role=role, code=code)
        _add_custom_member(farm_a, name, role)
        kinds[name] = codes
    return kinds


def _add_custom_member(farm: Farm, username: str, role: Role) -> None:
    person = Person.objects.create_person(password=PASSWORD)
    with farm_context(farm):
        Membership.objects.create(
            person=person, role="custom", custom_role=role, farm_username=username[:50]
        )


def expected_allowed(kind: str, codes: set[str] | None, needed: str) -> bool:
    if kind == "owner":
        return True
    if kind == "admin":  # every grantable code, never an Owner-only one
        return needed not in OWNER_ONLY and needed != "data.export"
    assert codes is not None
    return needed in codes


def test_role_by_route_matrix(people: dict[str, set[str] | None]) -> None:
    routes = farm_routes()
    failures: list[str] = []
    clients = {name: login(name) for name in people}
    anonymous = Client()
    anonymous.raise_request_exception = False
    for route, callback in routes:
        url = sample_url(route)
        for method in methods_of(callback):
            if route in ANY:
                needed_any = ANY[route]
            else:
                read, write = EXPECTED[route]
                needed = read if method == "get" else (write or read)
            status = call(anonymous, method, url)
            if status not in (401, 403):
                failures.append(f"anonymous {method.upper()} {url} -> {status}")
            for name, codes in people.items():
                got = call(clients[name], method, url)
                if route in ANY:
                    allowed = name in ("owner", "admin") or bool(codes and codes & needed_any)
                else:
                    allowed = expected_allowed(name, codes, needed)
                if allowed and got in (401, 403):
                    failures.append(f"{name} {method.upper()} {url} refused ({got})")
                if allowed and got >= 500:
                    failures.append(f"{name} {method.upper()} {url} crashed ({got})")
                if not allowed and got != 403:
                    failures.append(f"{name} {method.upper()} {url} should be 403, got {got}")
    assert not failures, "\n".join(failures)


def test_deactivated_person_is_refused_everywhere(
    farm_a: Farm, people: dict[str, set[str] | None]
) -> None:
    client = login("admin")
    with farm_context(farm_a):
        Membership.objects.filter(farm_username="admin").update(is_active=False)
    bad: list[str] = []
    for route, callback in farm_routes():
        for method in methods_of(callback):
            got = call(client, method, sample_url(route))
            if got not in (401, 403):
                bad.append(f"{method.upper()} {route} -> {got}")
    assert not bad, "\n".join(bad)


def test_me_returns_the_codes_the_menu_uses(people: dict[str, set[str] | None]) -> None:
    owner = login("owner").get("/api/auth/me/", HTTP_HOST=HOST).json()
    admin = login("admin").get("/api/auth/me/", HTTP_HOST=HOST).json()
    entry = login("entry").get("/api/auth/me/", HTTP_HOST=HOST).json()
    assert "approvals.decide" in owner["permissions"] and "data.export" in owner["permissions"]
    assert "approvals.decide" not in admin["permissions"]
    assert "sales.view" in admin["permissions"] and "users.view" in admin["permissions"]
    assert entry["permissions"] == ["payments.create", "sales.create"]
    assert entry["role"] == "custom" and entry["role_name"] == "entry"
    assert owner["role_name"] == "Owner"
