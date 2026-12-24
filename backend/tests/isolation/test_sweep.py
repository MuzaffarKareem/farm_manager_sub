"""Isolation tests 1 and 2 (SRS 22.2): an endpoint sweep and lists with two farms' data.

The sweep walks the farm URL configuration, so a route added in any later milestone is covered
without editing this file. Farm A holds data in every module; a signed-in user of Farm B calls
every route with Farm A's ids and must never get A's data back.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver

from apps.cash.models import FinancialAccount
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.masters import services as masters
from apps.masters.models import Customer, Item, ItemCategory
from apps.payments import services as pay_services
from apps.sales import services as sales
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
A, B = "farm-a.localhost", "farm-b.localhost"
MARK = "ZZMARKA"  # appears in names only farm A knows
SKIP_PREFIXES = ("health/", "api/auth/")  # public or session endpoints, tested elsewhere


def routes() -> list[tuple[str, str]]:
    """(pattern with converters, route kinds) for every route of the farm URLconf."""
    found: list[str] = []

    def walk(patterns: Any, prefix: str) -> None:
        for p in patterns:
            if isinstance(p, URLResolver):
                walk(p.url_patterns, prefix + str(p.pattern))
            elif isinstance(p, URLPattern):
                found.append(prefix + str(p.pattern))

    walk(get_resolver("config.urls_farm").url_patterns, "")
    return [(r, "") for r in found if not r.startswith(SKIP_PREFIXES)]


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


@pytest.fixture
def two_farms(farm_a: Farm, farm_b: Farm) -> dict[str, Any]:
    owner_a = make_member(farm_a, "owner", role="owner")
    make_member(farm_b, "boss-b", role="owner")
    ids: dict[str, list[int]] = {}
    with farm_context(farm_a):
        apply_starter_template()
        cust = masters.create_customer(actor=owner_a, name=f"{MARK} customer")
        cat = ItemCategory.objects.get(name="Eggs")
        item = masters.create_item(
            actor=owner_a, name=f"{MARK} item", category=cat, kind="egg", default_box_rate="1.00"
        )
        bank = __import__("apps.cash.services", fromlist=["x"]).add_bank_account(
            actor=owner_a, name=f"{MARK} bank"
        )
        cash = FinancialAccount.objects.get(kind="farm_cash")
        inv = sales.create_invoice(
            actor=owner_a,
            customer_id=cust.pk,
            doc_date=__import__("datetime").date(2026, 11, 5),
            memo=f"{MARK} memo",
            lines=[{"item_id": item.pk, "rate": "10.00", "parts": {"box": 1}}],
        )
        pay = pay_services.create_payment(
            actor=owner_a,
            customer_id=cust.pk,
            financial_account_id=cash.pk,
            amount="5.00",
            doc_date=__import__("datetime").date(2026, 11, 6),
            memo=f"{MARK} pay",
        )
        ob = sales.create_opening_balance(
            actor=owner_a,
            customer_id=cust.pk,
            doc_date=__import__("datetime").date(2026, 11, 1),
            amount="3.00",
            memo=f"{MARK} ob",
        )
        partner = __import__("apps.partners.services", fromlist=["x"]).create_partner(
            actor=owner_a, name=f"{MARK} partner"
        )
        custody = FinancialAccount.objects.get(partner=partner)
        head = __import__("apps.expenses.models", fromlist=["x"]).ExpenseHead.objects.get(
            name="Feed"
        )
        from apps.cash import services as cash_services

        d = __import__("datetime").date(2026, 11, 7)
        cob = cash_services.create_opening_balance(
            actor=owner_a,
            financial_account_id=cash.pk,
            amount="9.00",
            doc_date=d,
            memo=f"{MARK} cob",
        )
        trf = cash_services.create_transfer(
            actor=owner_a,
            from_account_id=cash.pk,
            to_account_id=bank.pk,
            amount="1.00",
            doc_date=d,
            memo=f"{MARK} trf",
        )
        adj = cash_services.create_adjustment(
            actor=owner_a,
            financial_account_id=cash.pk,
            direction="over",
            amount="1.00",
            doc_date=d,
            memo=f"{MARK} adj",
        )
        count = cash_services.create_count(
            actor=owner_a,
            financial_account_id=cash.pk,
            count_date=d,
            notes={"100": 1},
            memo=f"{MARK} count",
        )
        from apps.expenses import services as exp_services

        exp = exp_services.create_expense(
            actor=owner_a,
            head_id=head.pk,
            amount="3.00",
            doc_date=d,
            memo=f"{MARK} exp",
            financial_account_id=cash.pk,
        )
        rmb = exp_services.create_reimbursement(
            actor=owner_a,
            partner_id=partner.pk,
            financial_account_id=cash.pk,
            amount="2.00",
            doc_date=d,
            memo=f"{MARK} rmb",
        )
        min_ = exp_services.create_money_in(
            actor=owner_a,
            financial_account_id=cash.pk,
            amount="4.00",
            doc_date=d,
            memo=f"{MARK} min",
        )
        from apps.partners import services as partner_services

        prf = partner_services.create_allocation(
            actor=owner_a,
            doc_date=d,
            memo=f"{MARK} prf",
            lines=[{"partner_id": partner.pk, "amount": "6.00"}],
        )
        wdr = partner_services.create_withdrawal(
            actor=owner_a,
            partner_id=partner.pk,
            financial_account_id=cash.pk,
            amount="1.00",
            doc_date=d,
            memo=f"{MARK} wdr",
        )
        from apps.approvals import services as approvals
        from apps.purchases import services as buying
        from apps.returns import services as returns_services

        vendor = buying.create_vendor(actor=owner_a, name=f"{MARK} vendor")
        pitem = buying.create_item(
            actor=owner_a, name=f"{MARK} pitem", unit_label="Bag", head_id=head.pk
        )
        vob = buying.create_opening_balance(
            actor=owner_a, vendor_id=vendor.pk, amount="7.00", doc_date=d, memo=f"{MARK} vob"
        )
        bill = buying.create_bill(
            actor=owner_a,
            vendor_id=vendor.pk,
            doc_date=d,
            vendor_bill_no=f"{MARK}-1",
            lines=[{"item_id": pitem.pk, "quantity": "2", "rate": "5.00"}],
            memo=f"{MARK} bill",
        )
        vpay = buying.create_vendor_payment(
            actor=owner_a,
            vendor_id=vendor.pk,
            financial_account_id=cash.pk,
            amount="1.00",
            doc_date=d,
            memo=f"{MARK} vpay",
        )
        vcn = buying.create_credit_note(
            actor=owner_a,
            vendor_id=vendor.pk,
            doc_date=d,
            kind="discount",
            amount="1.00",
            memo=f"{MARK} vcn",
        )
        inv2 = approvals.approve(
            sales.create_invoice(
                actor=owner_a,
                customer_id=cust.pk,
                doc_date=d,
                lines=[{"item_id": item.pk, "rate": "10.00", "parts": {"box": 1}}],
            ),
            actor=owner_a,
        )
        approvals.approve(
            pay_services.create_payment(
                actor=owner_a,
                customer_id=cust.pk,
                financial_account_id=cash.pk,
                amount="40.00",
                doc_date=d,
            ),
            actor=owner_a,
        )
        ret = returns_services.create_return(
            actor=owner_a,
            invoice_id=inv2.pk,
            doc_date=d,
            lines=[{"item_id": item.pk, "rate": "10.00", "parts": {"egg": 36}}],
            memo=f"{MARK} ret",
        )
        rfd = pay_services.create_refund(
            actor=owner_a,
            customer_id=cust.pk,
            financial_account_id=cash.pk,
            amount="2.00",
            doc_date=d,
            memo=f"{MARK} rfd",
        )
        ids = {
            "vendors": [vendor.pk],
            "pitems": [pitem.pk],
            "counts": [count.pk],
            "partners": [partner.pk],
            "heads": [head.pk],
            "customers": [cust.pk, Customer.objects.get(is_walk_in=True).pk],
            "items": [item.pk, Item.objects.get(name="L1").pk],
            "accounts": [bank.pk, cash.pk, custody.pk],
            "docs": [
                inv.pk,
                pay.pk,
                ob.pk,
                cob.pk,
                trf.pk,
                adj.pk,
                exp.pk,
                rmb.pk,
                min_.pk,
                prf.pk,
                wdr.pk,
                vob.pk,
                bill.pk,
                vpay.pk,
                vcn.pk,
                ret.pk,
                rfd.pk,
            ],
            "categories": [cat.pk],
        }
    with farm_context(farm_b):
        apply_starter_template()
    return {"ids": ids}


# Which of Farm A's ids a route can be tried with. Ids come from one sequence PER TABLE, so an id
# of Farm A's item can equal an id of Farm B's own customer; trying it on the customers route
# would be testing Farm B's real row. Routes are matched to the table they serve. Tables on which
# Farm B holds no row of its own (documents, partners) are safe for any route, and are the
# fallback for a route this map does not know yet.
ROUTE_GROUPS = [
    ("purchases/items", "pitems"),
    ("purchases/vendors", "vendors"),
    ("customers", "customers"),
    ("counts", "counts"),
    ("categories", "categories"),
    ("items", "items"),
    ("accounts", "accounts"),
    ("heads", "heads"),
]
NO_OWN_ROWS_IN_B = ("docs", "partners")


def candidates(ids: dict[str, list[int]], route: str = "") -> list[int]:
    for keyword, group in ROUTE_GROUPS:
        if keyword in route:
            return sorted(ids.get(group, []))
    return sorted({i for g in NO_OWN_ROWS_IN_B for i in ids.get(g, [])})


def fill(route: str, value: int, action: str) -> str:
    path = re.sub(r"<int:\w+>", str(value), route)
    path = re.sub(r"<str:doc_type>", "INV", path)
    path = re.sub(r"<str:action>", action, path)
    return "/" + path


def test_the_sweep_actually_finds_the_routes() -> None:
    found = [r for r, _ in routes()]
    assert len(found) >= 20 and any("<int:pk>" in r for r in found)


def test_no_route_gives_farm_b_any_of_farm_as_data(two_farms: dict[str, Any]) -> None:
    b = login(B, "boss-b")
    problems: list[str] = []
    for route, _ in routes():
        takes_id = "<int:" in route
        values = candidates(two_farms["ids"], route) if takes_id else [0]
        actions = (
            ["approve", "reject", "cancel", "reverse", "deactivate", "activate"]
            if "<str:action>" in route
            else ["x"]
        )
        for value in values:
            for action in actions:
                path = fill(route, value, action)
                for method in ("get", "post", "patch", "put", "delete"):
                    extra = {"HTTP_IDEMPOTENCY_KEY": f"sweep-{method}-{value}"}
                    r = (
                        getattr(b, method)(
                            path,
                            {} if method != "get" else None,
                            content_type="application/json",
                            HTTP_HOST=B,
                            **extra,
                        )
                        if method != "get"
                        else b.get(path, HTTP_HOST=B)
                    )
                    text = r.content.decode(errors="replace")
                    if MARK in text:
                        problems.append(f"{method.upper()} {path} leaked Farm A text")
                    if takes_id and r.status_code in (200, 201, 204):
                        problems.append(
                            f"{method.upper()} {path} answered {r.status_code} for another farm id"
                        )
                    if r.status_code >= 500:
                        problems.append(f"{method.upper()} {path} crashed with {r.status_code}")
    assert not problems, "\n".join(problems[:20])


_ALL = "from=2000-01-01&to=2099-12-31"
REPORT_URLS = [
    f"/api/reports/{name}/?{_ALL}"
    for name in (
        "daily-sales",
        "eggs-by-category",
        "average-rate",
        "sales-by-customer",
        "payments-received",
    )
] + [
    f"/api/reports/payments-received/?{_ALL}&group=account",
    "/api/reports/trial-balance/?as_of=2099-12-31",
    "/api/reports/money-check/?as_of=2099-12-31",
    "/api/reports/day-summary/?day=2026-11-05",
    "/api/reports/receivables-aging/?as_of=2099-12-31",
    "/api/reports/payables-aging/?as_of=2099-12-31",
    "/api/reports/partner-balances/?as_of=2099-12-31",
    f"/api/reports/expense-detail/?{_ALL}",
    "/api/reports/monthly-summary/?from=2026-01-01&to=2026-12-31",
    "/api/reports/carry-over/?month=2026-11",
    f"/api/reports/income-expenses/?{_ALL}",
    f"/api/reports/cost-per-box/?{_ALL}",
]


def test_every_list_of_farm_b_is_free_of_farm_as_rows(two_farms: dict[str, Any]) -> None:
    b = login(B, "boss-b")
    a = login(A, "owner")
    lists = [
        "/api/masters/customers/",
        "/api/masters/items/",
        "/api/masters/categories/",
        "/api/cash/accounts/",
        "/api/sales/invoices/",
        "/api/sales/opening-balances/",
        "/api/payments/",
        "/api/approvals/queue/",
        "/api/sales/last-rates/",
        "/api/cash/opening-balances/",
        "/api/cash/transfers/",
        "/api/cash/adjustments/",
        "/api/cash/counts/",
        "/api/expenses/expenses/",
        "/api/expenses/reimbursements/",
        "/api/expenses/money-in/",
        "/api/expenses/heads/",
        "/api/expenses/totals/",
        "/api/partners/",
        "/api/partners/allocations/",
        "/api/partners/withdrawals/",
        "/api/partners/shares/",
        "/api/purchases/vendors/",
        "/api/purchases/items/",
        "/api/purchases/opening-balances/",
        "/api/purchases/bills/",
        "/api/purchases/payments/",
        "/api/purchases/credit-notes/",
        "/api/returns/",
        "/api/payments/refunds/",
        "/api/ledger/accounts/",
        "/api/ledger/trial-balance/?as_of=2026-12-31",
        *REPORT_URLS,
        "/api/reports/dashboard/?period=custom&from=2026-01-01&to=2026-12-31",
    ]
    for url in REPORT_URLS:  # the same reports as CSV downloads
        for host, who in ((B, b), (A, a)):
            r = who.get(f"{url}&as=csv", HTTP_HOST=host)
            assert r.status_code == 200 and r["Content-Type"].startswith("text/csv"), url
            if host == B:
                assert MARK not in r.content.decode(), f"{url} CSV shows Farm A's data to Farm B"
    for url in lists:
        text_b = b.get(url, HTTP_HOST=B).content.decode()
        text_a = a.get(url, HTTP_HOST=A).content.decode()
        assert MARK not in text_b, f"{url} shows Farm A's data to Farm B"
        assert json.loads(text_b) is not None and text_a  # both answer
    # farm B's queue and money lists are empty, A's are not
    assert b.get("/api/approvals/queue/", HTTP_HOST=B).json() == []
    assert len(a.get("/api/approvals/queue/", HTTP_HOST=A).json()) == 17
    assert b.get("/api/payments/", HTTP_HOST=B).json()["count"] == 0
    assert b.get("/api/sales/invoices/", HTTP_HOST=B).json()["total"] == "0.00"
    assert [x["name"] for x in b.get("/api/cash/accounts/", HTTP_HOST=B).json()] == ["Farm Cash"]
    b_customers = [x["name"] for x in b.get("/api/masters/customers/", HTTP_HOST=B).json()]
    assert b_customers == ["Walk-in customer"]


def test_control_the_same_walk_as_farm_a_does_reach_its_data(two_farms: dict[str, Any]) -> None:
    """If this found nothing, the sweep above would be passing for the wrong reason."""
    a = login(A, "owner")
    hits, leaks = 0, 0
    for route, _ in routes():
        if "<int:pk>" not in route or "<str:action>" in route:
            continue
        for value in candidates(two_farms["ids"], route):
            r = a.get(fill(route, value, "x"), HTTP_HOST=A)
            if r.status_code == 200:
                hits += 1
                leaks += MARK in r.content.decode()
    assert hits >= 5 and leaks >= 2


def test_control_farm_a_reaches_its_purchases_returns_and_refunds(
    two_farms: dict[str, Any],
) -> None:
    """The M5 routes are walked with real ids, so the sweep's silence about them means something."""
    a = login(A, "owner")
    ids = two_farms["ids"]
    docs = ids["docs"]
    got = {
        "vendor": a.get(f"/api/purchases/vendors/{ids['vendors'][0]}/", HTTP_HOST=A),
        "item": a.get(f"/api/purchases/items/{ids['pitems'][0]}/", HTTP_HOST=A),
        "statement": a.get(f"/api/purchases/vendors/{ids['vendors'][0]}/statement/", HTTP_HOST=A),
        "bill": a.get(f"/api/purchases/bills/{docs[-5]}/", HTTP_HOST=A),
        "credit_note": a.get(f"/api/purchases/credit-notes/{docs[-3]}/", HTTP_HOST=A),
        "return": a.get(f"/api/returns/{docs[-2]}/", HTTP_HOST=A),
        "refund": a.get(f"/api/payments/refunds/{docs[-1]}/", HTTP_HOST=A),
    }
    assert {k: r.status_code for k, r in got.items()} == dict.fromkeys(got, 200)
    assert all(MARK in r.content.decode() for k, r in got.items() if k not in ("item",))


def test_control_farm_a_reaches_its_own_data_in_the_reports(two_farms: dict[str, Any]) -> None:
    a = login(A, "owner")
    text = a.get(f"/api/reports/sales-by-customer/?{_ALL}", HTTP_HOST=A).content.decode()
    assert MARK in text
    b = login(B, "boss-b")
    assert (
        MARK not in b.get(f"/api/reports/sales-by-customer/?{_ALL}", HTTP_HOST=B).content.decode()
    )


def test_the_cash_book_will_not_show_another_farms_account(two_farms: dict[str, Any]) -> None:
    a, b = login(A, "owner"), login(B, "boss-b")
    for account_id in two_farms["ids"]["accounts"]:
        url = f"/api/reports/cash-book/?account={account_id}&{_ALL}"
        assert a.get(url, HTTP_HOST=A).status_code == 200
        r = b.get(url, HTTP_HOST=B)
        assert r.status_code == 400, f"Farm B read Farm A's account {account_id}"
        assert MARK not in r.content.decode()


def test_people_roles_invitations_audit_support_and_pickers_never_cross(
    two_farms: dict[str, Any],
) -> None:
    """M7: everything the users screens list is per farm. Farm A holds marked rows of each kind;
    Farm B's owner must never see one, while Farm A's own owner does (the control)."""
    a, b = login(A, "owner"), login(B, "boss-b")

    def post(c: Any, host: str, url: str, data: dict[str, Any]) -> Any:
        r = c.post(url, json.dumps(data), content_type="application/json", HTTP_HOST=host)
        assert r.status_code in (200, 201), (url, r.content)
        return r

    role = post(a, A, "/api/roles/", {"name": f"{MARK} role", "codes": ["sales.view"]}).json()
    post(
        a,
        A,
        "/api/users/",
        {
            "farm_username": "zzmarka-user",
            "password": "a-very-long-secret-7",
            "role": "custom",
            "custom_role_id": role["id"],
        },
    )
    post(a, A, "/api/invitations/", {"role": "custom", "custom_role_id": role["id"]})
    post(a, A, "/api/support/allow/", {"hours": 2})
    urls = [
        "/api/users/",
        "/api/roles/",
        "/api/invitations/",
        "/api/support/",
        "/api/audit/?page_size=200",
        "/api/pickers/customers/",
        "/api/pickers/items/",
        "/api/pickers/accounts/",
        "/api/pickers/partners/",
        "/api/auth/farms/",
    ]
    for url in urls:
        text_b = b.get(url, HTTP_HOST=B).content.decode()
        assert MARK.lower() not in text_b.lower(), f"{url} shows Farm A's data to Farm B"
    for url in urls[:3] + urls[4:6]:  # control: the same lists do show the marked rows to Farm A
        assert MARK.lower() in a.get(url, HTTP_HOST=A).content.decode().lower(), url
    assert a.get("/api/support/", HTTP_HOST=A).json()["active"] is not None  # control
    assert b.get("/api/support/", HTTP_HOST=B).json()["active"] is None
    assert [x["name"] for x in b.get("/api/auth/farms/", HTTP_HOST=B).json()] == ["Farm B"]
