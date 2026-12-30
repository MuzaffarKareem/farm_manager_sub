"""M8b: the write guard and the sign-in rules, state by state (SRS 18.2, FR-B2, FR-B3, 18.4)."""

from __future__ import annotations

import ast
import datetime as dt
import json
import pathlib
from typing import Any

import pytest
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver
from django.utils import timezone

from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.subscriptions import services as s
from apps.subscriptions.models import Plan, Subscription
from tests.accounts.helpers import PASSWORD, A, custom_member, sign_in
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]

STATES = [s.TRIAL, s.ACTIVE, s.PAST_DUE, s.SUSPENDED, s.CANCELLED]
WRITABLE = {s.TRIAL, s.ACTIVE, s.PAST_DUE}
# role -> may sign in, per state (SRS 18.2)
CAN_SIGN_IN = {
    s.TRIAL: {"owner", "admin", "clerk"},
    s.ACTIVE: {"owner", "admin", "clerk"},
    s.PAST_DUE: {"owner", "admin", "clerk"},
    s.SUSPENDED: {"owner", "admin"},
    s.CANCELLED: {"owner"},
}


def post(c: Client, url: str, data: Any = None, host: str = A, key: str | None = None) -> Any:
    extra: Any = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    return c.post(
        url, json.dumps(data or {}), content_type="application/json", HTTP_HOST=host, **extra
    )


def set_state(farm: Farm, state: str) -> None:
    """Move the farm to ``state`` as of the real clock."""
    now = timezone.now()
    sub = Subscription.objects.get(farm=farm)
    sub.on_hold, sub.period_end, sub.period_start = False, None, None
    sub.cancel_at_period_end, sub.cancelled_at, sub.state = False, None, s.TRIAL
    sub.trial_ends_at = now + dt.timedelta(days=10)
    if state == s.TRIAL:
        sub.trial_ends_at, sub.period_end = now + dt.timedelta(days=10), None
        sub.save()
    elif state == s.ACTIVE:
        sub.save()
        s.record_payment(farm, plan_code="standard", now=now)
    elif state == s.PAST_DUE:
        sub.save()
        s.record_payment(farm, plan_code="standard", now=now - dt.timedelta(days=33))  # +30 d
    elif state == s.SUSPENDED:
        sub.trial_ends_at, sub.period_end = now - dt.timedelta(days=1), None
        sub.save()
    else:
        sub.save()
        s.cancel(farm, now=now)
    s.evaluate(farm, now=now)
    assert s.current_state(farm) == state


@pytest.fixture
def farm(farm_a: Farm) -> Farm:
    make_member(farm_a, "owner", role="owner")
    make_member(farm_a, "admin", role="admin")
    custom_member(farm_a, "clerk", ["masters.view", "masters.change"])
    Plan.objects.filter(code="trial").update(max_people=10)  # the point here is the state
    with farm_context(farm_a):
        apply_starter_template()
    return farm_a


# --- the state table, row by row ----------------------------------------------------------------


@pytest.mark.parametrize("state", STATES)
def test_state_table_row_by_row(farm: Farm, state: str) -> None:
    clients = {name: sign_in(A, name) for name in ("owner", "admin", "clerk")}  # all in, in trial
    bank = post(clients["admin"], "/api/cash/accounts/", {"name": "HBL"}).json()["id"]
    body = {"financial_account_id": bank, "amount": "10.00", "doc_date": "2026-11-05"}
    pending = post(clients["admin"], "/api/cash/opening-balances/", body, key="pending-1")
    assert pending.status_code == 201
    set_state(farm, state)

    for role in ("owner", "admin", "clerk"):
        c = clients[role]
        if role not in CAN_SIGN_IN[state]:
            # an open session of a role the state locks out ends on its next request
            assert c.get("/api/masters/customers/", HTTP_HOST=A).status_code in (401, 403), role
            again = Client().post(
                "/api/auth/login/",
                {"username": role, "password": PASSWORD},
                content_type="application/json",
                HTTP_HOST=A,
            )
            assert again.status_code == 403 and "subscription" in again.json()["detail"], role
            continue
        # view, print and CSV: always (FR-B3)
        assert c.get("/api/masters/customers/", HTTP_HOST=A).status_code == 200, role
        if role != "clerk":
            assert c.get("/api/cash/accounts/", HTTP_HOST=A).status_code == 200
            assert (
                c.get("/api/ledger/trial-balance/?as_of=2026-12-31", HTTP_HOST=A).status_code == 200
            )
        # create or edit
        made = post(c, "/api/masters/customers/", {"name": f"Cust {role}"})
        if state in WRITABLE:
            assert made.status_code == 201, (role, made.content)
        else:
            assert made.status_code == 403 and "subscription" in made.json()["detail"], role

    owner = clients["owner"]
    approve = post(owner, f"/api/approvals/COB/{pending.json()['id']}/approve/")
    add = post(
        owner,
        "/api/users/",
        {"farm_username": "newbie", "password": "a-very-long-secret-7", "role": "admin"},
    )
    if state in WRITABLE:
        assert approve.status_code == 200, approve.content
        assert add.status_code == 201, add.content
    else:
        assert approve.status_code == 403 and "subscription" in approve.json()["detail"]
        assert add.status_code == 403
        # nothing is lost: the pending entry is still there, waiting
        shown = owner.get(f"/api/cash/opening-balances/{pending.json()['id']}/", HTTP_HOST=A).json()
        assert shown["status"] == "pending"


@pytest.mark.parametrize("state", [s.SUSPENDED, s.CANCELLED])
def test_the_owner_can_still_ask_for_support_and_change_their_password(
    farm: Farm, state: str
) -> None:
    owner = sign_in(A, "owner")
    set_state(farm, state)
    assert post(owner, "/api/support/allow/", {"hours": 2}).status_code == 201
    assert post(owner, "/api/support/end/", {}).status_code == 200
    changed = post(
        owner,
        "/api/auth/change-password/",
        {"current_password": PASSWORD, "new_password": "another-long-secret-9"},
    )
    assert changed.status_code == 200, changed.content


def test_a_blocked_write_leaves_nothing_behind_and_a_return_to_active_reopens_it(
    farm: Farm,
) -> None:
    owner = sign_in(A, "owner")
    set_state(farm, s.SUSPENDED)
    assert post(owner, "/api/masters/customers/", {"name": "Late"}).status_code == 403
    s.record_payment(farm, plan_code="standard")
    assert post(owner, "/api/masters/customers/", {"name": "Late"}).status_code == 201
    names = [c["name"] for c in owner.get("/api/masters/customers/", HTTP_HOST=A).json()]
    assert names.count("Late") == 1


def test_a_posting_already_running_finishes(farm: Farm, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-B2: the guard runs at the START of a write; a flip inside it changes nothing."""
    from apps.masters import services as masters

    owner = _person(farm, "owner")
    real = masters.Customer.save

    def flip_then_save(self: Any, *a: Any, **k: Any) -> Any:
        Subscription.objects.filter(farm=farm).update(on_hold=True)  # suspended mid-write
        return real(self, *a, **k)

    monkeypatch.setattr(masters.Customer, "save", flip_then_save)
    with farm_context(farm):
        made = masters.create_customer(actor=owner, name="Midway")
    monkeypatch.undo()
    assert made.pk and s.current_state(farm) == s.SUSPENDED
    with farm_context(farm), pytest.raises(Exception, match="suspended"):
        masters.create_customer(actor=owner, name="After")


def _person(farm: Farm, username: str) -> Any:
    from apps.accounts.models import Membership

    with farm_context(farm):
        return Membership.objects.select_related("person").get(farm_username=username).person


def test_a_read_only_farm_takes_nobody_new_and_an_invalid_code_gets_the_same_answer(
    farm: Farm,
) -> None:
    owner = sign_in(A, "owner")
    code = post(owner, "/api/invitations/", {"role": "admin"}).json()["code"]
    set_state(farm, s.SUSPENDED)
    join = {"code": code, "farm_username": "joiner", "password": "a-very-long-secret-7"}
    r = post(Client(), "/api/auth/join/", join)
    assert r.status_code == 400 and "subscription" in r.json()["detail"]
    junk = post(Client(), "/api/auth/join/", {**join, "code": "AAAA-AAAA-AAAA-AAAA"})
    assert junk.status_code == 400 and "subscription" not in junk.json()["detail"]  # no state leaks
    set_state(farm, s.ACTIVE)
    assert post(Client(), "/api/auth/join/", join).status_code in (200, 201)


def test_a_farm_without_a_subscription_fails_closed(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    Subscription.objects.filter(farm=farm).delete()
    assert owner.get("/api/masters/customers/", HTTP_HOST=A).status_code in (401, 403)
    assert post(
        Client(), "/api/auth/login/", {"username": "owner", "password": PASSWORD}
    ).status_code in (400, 403)


def test_the_other_farm_is_not_affected(farm: Farm, farm_b: Farm) -> None:
    make_member(farm_b, "boss", role="owner")
    set_state(farm, s.SUSPENDED)
    boss = sign_in("farm-b.localhost", "boss")
    r = post(boss, "/api/masters/customers/", {"name": "Fine"}, host="farm-b.localhost")
    assert r.status_code == 201


# --- the build tests: nothing that writes can slip past the guard -------------------------------


def _write_routes() -> list[tuple[str, Any, list[str]]]:
    safe = {"get", "head", "options"}
    found: list[tuple[str, Any]] = []

    def walk(patterns: Any, prefix: str) -> None:
        for p in patterns:
            if isinstance(p, URLResolver):
                walk(p.url_patterns, prefix + str(p.pattern))
            elif isinstance(p, URLPattern):
                found.append((prefix + str(p.pattern), p.callback))

    walk(get_resolver("config.urls_farm").url_patterns, "")
    out = []
    for route, cb in found:
        if route.startswith(("health/", "api/auth/")):
            continue  # sign-in, join, password: open in every state by design (FR-B3)
        methods = [m for m in cb.cls.http_method_names if m not in safe]
        if methods:
            out.append((route, cb, methods))
    return out


def _fill(route: str) -> str:
    import re

    url = re.sub(r"<int:\w+>", "1", route)
    return "/" + re.sub(r"<\w+:\w+>|<\w+>", "x", url)


# A write route that may work in every state, by design. Keep this list short and reasoned.
OPEN_WHEN_READ_ONLY = {
    "api/support/allow/",
    "api/support/end/",
    "api/subscription/cancel/",
    "api/subscription/keep/",
    "api/subscription/plan/",  # a lapsed farm must be able to choose a plan and be billed
}


def test_every_write_route_carries_the_subscription_guard() -> None:
    routes = _write_routes()
    assert len(routes) > 60
    problems = []
    for route, cb, _ in routes:
        guard = cb.cls.permission_classes[0]
        guarded = getattr(guard, "guards_writes", False)
        if route in OPEN_WHEN_READ_ONLY:
            if guarded:
                problems.append(f"{route} is on the open list but is guarded")
        elif not guarded:
            problems.append(f"{route} writes and has no subscription guard")
    assert not problems, "\n".join(problems)


def test_every_write_route_refuses_in_a_read_only_farm(farm: Farm) -> None:
    owner = sign_in(A, "owner")
    set_state(farm, s.SUSPENDED)
    for route, _, methods in _write_routes():
        if route in OPEN_WHEN_READ_ONLY:
            continue
        for method in methods:
            r = getattr(owner, method)(
                _fill(route), "{}", content_type="application/json", HTTP_HOST=A
            )
            assert r.status_code == 403 and "subscription" in r.json().get("detail", ""), (
                method,
                route,
                r.status_code,
            )


def test_every_writing_service_function_starts_with_a_guard() -> None:
    """Static: a public service function that takes ``actor`` must reach a guard, directly or by
    calling another service function that does. A new function that forgets fails here."""
    guards = {"require_member", "require_owner", "require_writable"}
    root = pathlib.Path(__file__).resolve().parents[2] / "apps"
    funcs: dict[tuple[str, str], tuple[bool, set[str]]] = {}
    for path in root.rglob("*.py"):
        if path.name != "services.py" and "services" not in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                args = {a.arg for a in node.args.args + node.args.kwonlyargs}
                calls = {
                    c.func.id if isinstance(c.func, ast.Name) else c.func.attr  # type: ignore[union-attr]
                    for c in ast.walk(node)
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Name | ast.Attribute)
                }
                funcs[(path.relative_to(root).as_posix(), node.name)] = ("actor" in args, calls)
    reached = {k for k, (_, calls) in funcs.items() if calls & guards}
    while True:
        names = {name for _, name in reached}
        more = {k for k, (_, calls) in funcs.items() if k not in reached and calls & names}
        if not more:
            break
        reached |= more
    # The guards themselves, the audit writer (called only after a guard), and the platform's own
    # subscription services (operator tools, M8d) are the written exemptions.

    def exempt(k: tuple[str, str]) -> bool:
        return (
            k[1] in guards
            or k == ("audit/services.py", "record")
            or k[0].startswith("subscriptions/")
        )

    missing = sorted(
        k
        for k, (has_actor, _) in funcs.items()
        if has_actor and not k[1].startswith("_") and k not in reached and not exempt(k)
    )
    assert not missing, f"writing services with no guard: {missing}"
