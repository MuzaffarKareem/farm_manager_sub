"""M9b: operator sign-in with its own lock, and the console API (SRS 19.1, FR-PL1)."""

from __future__ import annotations

import ast
import datetime
import json
from pathlib import Path
from typing import Any

import pytest
from django.test import Client, RequestFactory
from django.utils import timezone

from apps.accounts.models import Person, SupportAccessGrant
from apps.console.middleware import ServerErrorLogMiddleware
from apps.console.models import Announcement, PlatformSignInFailure, ServerError
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.farms.starter import apply_starter_template
from apps.onboarding.provisioning import provision_farm
from apps.subscriptions.models import Plan, PlatformAuditEvent
from apps.subscriptions.services import ensure_default_plans
from tests.accounts.helpers import PASSWORD, A, sign_in
from tests.conftest import make_farm, make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]

P = "platform.localhost"
OP_PASSWORD = "operator-long-pass-1"


def post(c: Client, url: str, data: Any = None, host: str = P) -> Any:
    return c.post(url, json.dumps(data or {}), content_type="application/json", HTTP_HOST=host)


def put(c: Client, url: str, data: Any, host: str = P) -> Any:
    return c.put(url, json.dumps(data), content_type="application/json", HTTP_HOST=host)


def get(c: Client, url: str, host: str = P) -> Any:
    return c.get(url, HTTP_HOST=host)


@pytest.fixture
def operator() -> Person:
    return Person.objects.create_operator("ops1", OP_PASSWORD, display_name="Ops One")


@pytest.fixture
def ops(operator: Person) -> Client:
    c = Client()
    assert (
        post(c, "/api/platform/login/", {"login_name": "ops1", "password": OP_PASSWORD}).status_code
        == 200
    )
    return c


@pytest.fixture
def farm() -> Farm:
    f = make_farm("Alpha Farm", A)
    with farm_context(f):
        apply_starter_template()
    return f


# --- sign-in ------------------------------------------------------------------------------------


def test_sign_in_and_out(operator: Person) -> None:
    c = Client()
    assert get(c, "/api/platform/me/").status_code in (401, 403)
    ok = post(c, "/api/platform/login/", {"login_name": "ops1", "password": OP_PASSWORD})
    assert ok.status_code == 200
    assert get(c, "/api/platform/me/").json() == {"login_name": "ops1", "display_name": "Ops One"}
    assert PlatformAuditEvent.objects.filter(action="operator.login").count() == 1
    assert post(c, "/api/platform/logout/").status_code == 200
    assert get(c, "/api/platform/me/").status_code in (401, 403)
    assert PlatformAuditEvent.objects.filter(action="operator.logout").count() == 1


def test_wrong_and_unknown_names_get_the_same_answer(operator: Person) -> None:
    c = Client()
    wrong = post(c, "/api/platform/login/", {"login_name": "ops1", "password": "nope-nope-nope"})
    unknown = post(c, "/api/platform/login/", {"login_name": "ghost", "password": "nope-nope-nope"})
    assert wrong.status_code == unknown.status_code == 400
    assert wrong.json() == unknown.json()


def test_a_farm_person_cannot_sign_in_on_the_platform_address() -> None:
    f = make_farm("F", A)
    with farm_context(f):
        apply_starter_template()
    make_member(f, "owner1", role="owner")
    r = post(Client(), "/api/platform/login/", {"login_name": "owner1", "password": PASSWORD})
    assert r.status_code == 400


def test_an_inactive_operator_cannot_sign_in(operator: Person) -> None:
    Person.objects.filter(pk=operator.pk).update(is_active=False)
    r = post(Client(), "/api/platform/login/", {"login_name": "ops1", "password": OP_PASSWORD})
    assert r.status_code == 400


def test_five_refusals_lock_the_name_and_the_right_password_is_then_refused(
    operator: Person,
) -> None:
    c = Client()
    for _ in range(5):
        post(c, "/api/platform/login/", {"login_name": "ops1", "password": "wrong-wrong-1"})
    locked = post(c, "/api/platform/login/", {"login_name": "ops1", "password": OP_PASSWORD})
    assert locked.status_code == 400
    assert locked.json() == {"detail": "Wrong login name or password."}
    assert PlatformAuditEvent.objects.filter(action="operator.lockout").count() == 1
    PlatformSignInFailure.objects.update(at=timezone.now() - datetime.timedelta(minutes=20))
    assert (
        post(c, "/api/platform/login/", {"login_name": "ops1", "password": OP_PASSWORD}).status_code
        == 200
    )


def test_a_success_clears_earlier_refusals(operator: Person) -> None:
    c = Client()
    for _ in range(3):
        post(c, "/api/platform/login/", {"login_name": "ops1", "password": "wrong-wrong-1"})
    assert (
        post(c, "/api/platform/login/", {"login_name": "ops1", "password": OP_PASSWORD}).status_code
        == 200
    )
    assert PlatformSignInFailure.objects.filter(login_name="ops1").count() == 0


def test_login_needs_the_csrf_token(operator: Person) -> None:
    c = Client(enforce_csrf_checks=True)
    r = post(c, "/api/platform/login/", {"login_name": "ops1", "password": OP_PASSWORD})
    assert r.status_code == 403
    assert get(c, "/api/platform/csrf/").status_code == 200
    token = c.cookies["csrftoken"].value
    r = c.post(
        "/api/platform/login/",
        json.dumps({"login_name": "ops1", "password": OP_PASSWORD}),
        content_type="application/json",
        HTTP_HOST=P,
        HTTP_X_CSRFTOKEN=token,
    )
    assert r.status_code == 200


def test_the_operator_session_is_host_only_and_eight_hours(ops: Client) -> None:
    cookie = ops.cookies["sessionid"]
    assert cookie["domain"] == ""
    assert 0 < int(cookie["max-age"]) <= 8 * 3600


GET_URLS = [
    "/api/platform/farms/", "/api/platform/plans/", "/api/platform/invoices/",
    "/api/platform/payments/", "/api/platform/support/", "/api/platform/announcements/",
    "/api/platform/audit/", "/api/platform/health/", "/api/platform/me/",
]  # fmt: skip


@pytest.mark.parametrize("url", GET_URLS)
def test_every_console_route_refuses_anonymous_and_farm_people(url: str, farm: Farm) -> None:
    assert get(Client(), url).status_code in (401, 403)
    make_member(farm, "owner1", role="owner")
    c = sign_in(A, "owner1")
    assert get(c, url).status_code in (401, 403, 404)  # a farm session is not an operator
    assert get(c, url, host=A).status_code == 404  # and the farm address has no console at all


def test_the_console_does_not_exist_on_a_farm_address(farm: Farm, ops: Client) -> None:
    assert get(ops, "/api/platform/farms/", host=A).status_code == 404


# --- farms --------------------------------------------------------------------------------------


def test_farm_list_has_account_data_only(ops: Client, farm: Farm) -> None:
    rows = get(ops, "/api/platform/farms/").json()
    row = next(r for r in rows if r["name"] == "Alpha Farm")
    assert row["address"] == A and row["state"] == "trial" and row["plan_code"] == "trial"
    assert set(row) == {
        "id", "name", "address", "plan", "plan_code", "state", "on_hold", "trial_ends_at",
        "paid_until", "cancel_pending", "created_at", "last_activity", "people", "people_limit",
    }  # fmt: skip
    assert [r["name"] for r in get(ops, "/api/platform/farms/?q=alph").json()] == ["Alpha Farm"]
    assert get(ops, "/api/platform/farms/?q=zzz").json() == []


def test_create_a_farm_from_the_console(ops: Client) -> None:
    r = post(
        ops,
        "/api/platform/farms/",
        {"name": "Delta Eggs", "address": "delta", "owner_username": "boss1", "time_zone": "UTC"},
    )
    assert r.status_code == 201
    out = r.json()
    assert out["address"] == "delta.localhost" and len(out["password"]) == 16
    assert PlatformAuditEvent.objects.get(action="farm.provisioned").actor.login_name == "ops1"  # type: ignore[union-attr]
    bad = post(ops, "/api/platform/farms/", {"name": "X", "address": "www", "owner_username": "b"})
    assert bad.status_code == 400 and bad.json()["detail"]
    dup = post(
        ops,
        "/api/platform/farms/",
        {"name": "Dup farm", "address": "delta", "owner_username": "boss9"},
    )
    assert dup.status_code == 400 and "taken" in dup.json()["detail"]


def test_a_typed_password_is_not_returned(ops: Client) -> None:
    r = post(
        ops,
        "/api/platform/farms/",
        {
            "name": "Typed",
            "address": "typedfarm",
            "owner_username": "boss2",
            "owner_password": "a-typed-first-pass-5",
        },
    )
    assert r.status_code == 201 and r.json()["password"] is None
    assert "a-typed-first-pass-5" not in r.content.decode()


def test_actions_move_the_farm_through_the_m8_rules(ops: Client, farm: Farm) -> None:
    base = f"/api/platform/farms/{farm.pk}"
    assert post(ops, f"{base}/extend-trial/", {"days": 10}).status_code == 200
    assert post(ops, f"{base}/extend-trial/", {"days": "x"}).status_code == 400
    assert post(ops, f"{base}/extend-trial/", {"days": 0}).status_code == 400
    r = post(ops, f"{base}/suspend/")
    assert r.status_code == 200 and r.json()["state"] == "suspended" and r.json()["on_hold"]
    assert post(ops, f"{base}/suspend/").status_code == 400  # already suspended
    r = post(ops, f"{base}/reactivate/")
    assert r.status_code == 200 and r.json()["state"] == "trial"
    assert post(ops, f"{base}/reactivate/").status_code == 400  # nothing on hold
    assert post(ops, f"{base}/evaluate/").status_code == 200
    assert post(ops, f"{base}/cancel/").json()["state"] == "cancelled"
    assert post(ops, "/api/platform/farms/99999/suspend/").status_code == 404
    assert post(ops, f"{base}/explode/").status_code == 404
    actions = set(PlatformAuditEvent.objects.values_list("action", flat=True))
    assert {"subscription.trial_extended", "subscription.suspended_by_operator"} <= actions


# --- plans --------------------------------------------------------------------------------------


def test_plans_listed_and_edited_with_checks_and_audit(ops: Client) -> None:
    ensure_default_plans()
    plans = get(ops, "/api/platform/plans/").json()
    codes = [p["code"] for p in plans]
    assert "trial" in codes and set(plans[0]["features"]) >= {"purchases"}
    pid = next(p["id"] for p in plans if p["code"] != "trial")
    r = put(ops, f"/api/platform/plans/{pid}/", {"max_people": 12, "features": {"export": "on"}})
    assert (
        r.status_code == 200
        and r.json()["max_people"] == 12
        and r.json()["features"]["export"] == "on"
    )
    ev = PlatformAuditEvent.objects.get(action="plan.edit")
    assert (
        ev.before["max_people"] != 12
        and ev.after["max_people"] == 12
        and ev.actor.login_name == "ops1"  # type: ignore[union-attr]
    )
    for bad in (
        {"max_people": 0}, {"max_people": "many"}, {"period_days": 9999}, {"grace_days": -1},
        {"name": "x"}, {"features": {"nope": "on"}}, {"features": {"export": "maybe"}},
    ):  # fmt: skip
        assert put(ops, f"/api/platform/plans/{pid}/", bad).status_code == 400, bad
    trial = Plan.objects.get(code="trial")
    assert put(ops, f"/api/platform/plans/{trial.pk}/", {"is_active": False}).status_code == 400
    assert put(ops, "/api/platform/plans/99999/", {}).status_code == 404


# --- billing ------------------------------------------------------------------------------------


def test_invoice_payment_credit_and_reversal_through_the_console(ops: Client, farm: Farm) -> None:
    paid_plan = Plan.objects.exclude(code="trial").order_by("sort").first()
    assert paid_plan is not None
    r = post(
        ops,
        "/api/platform/invoices/",
        {
            "farm_id": farm.pk,
            "plan_code": paid_plan.code,
            "amount": "100.00",
            "due_date": "2027-01-15",
        },
    )
    assert r.status_code == 201, r.content
    inv = r.json()
    assert (
        inv["amount"] == "100.00" and inv["outstanding"] == "100.00" and inv["farm"] == "Alpha Farm"
    )
    assert (
        post(
            ops,
            "/api/platform/invoices/",
            {"farm_id": 99999, "plan_code": paid_plan.code, "amount": "1"},
        ).status_code
        == 400
    )
    assert (
        post(
            ops,
            "/api/platform/invoices/",
            {"farm_id": farm.pk, "plan_code": "trial", "amount": "1"},
        ).status_code
        == 400
    )
    pay = post(
        ops,
        f"/api/platform/invoices/{inv['id']}/payments/",
        {"amount": "100.00", "paid_on": "2027-01-02", "reference": "TX1"},
    )
    assert pay.status_code == 201 and pay.json()["amount"] == "100.00"
    assert get(ops, "/api/platform/farms/").json()[0]["state"] == "active"
    assert (
        post(
            ops,
            f"/api/platform/invoices/{inv['id']}/payments/",
            {"amount": "1", "paid_on": "nonsense"},
        ).status_code
        == 400
    )
    assert get(ops, f"/api/platform/payments/?farm={farm.pk}").json()[0]["reference"] == "TX1"
    back = post(ops, f"/api/platform/payments/{pay.json()['id']}/reverse/", {"memo": "bounced"})
    assert back.status_code == 201 and back.json()["kind"] == "reversal"
    assert get(ops, f"/api/platform/payments/?farm={farm.pk}").json()[1]["reversed"] is True
    assert (
        post(ops, f"/api/platform/payments/{pay.json()['id']}/reverse/").status_code == 400
    )  # once only
    credit = post(
        ops, f"/api/platform/invoices/{inv['id']}/credit/", {"amount": "10.00", "memo": "fix"}
    )
    assert credit.status_code == 400 or credit.json()["kind"] == "credit_note"
    rows = get(ops, f"/api/platform/invoices/?farm={farm.pk}").json()
    assert rows and rows[0]["number"]
    assert post(ops, "/api/platform/invoices/99999/credit/", {"amount": "1"}).status_code == 404
    assert post(ops, "/api/platform/invoices/99999/payments/", {}).status_code == 404
    assert post(ops, "/api/platform/payments/99999/reverse/").status_code == 404
    assert get(ops, "/api/platform/invoices/?overdue=1").status_code == 200


# --- support, announcements, audit, health ------------------------------------------------------


def test_support_requests_show_grants_but_nothing_inside_the_farm(ops: Client, farm: Farm) -> None:
    owner = make_member(farm, "owner1", role="owner")
    now = timezone.now()
    SupportAccessGrant.objects.create(
        farm=farm, granted_by=owner, starts_at=now, ends_at=now + datetime.timedelta(hours=2)
    )
    rows = get(ops, "/api/platform/support/").json()
    assert len(rows) == 1 and rows[0]["farm"] == "Alpha Farm" and rows[0]["active"] is True
    assert set(rows[0]) == {"id", "farm_id", "farm", "starts_at", "ends_at", "ended_at", "active"}


def test_announcements_create_validate_and_end(ops: Client, farm: Farm) -> None:
    r = post(ops, "/api/platform/announcements/", {"text": "Maintenance tonight at 22:00"})
    assert r.status_code == 201 and r.json()["live"] is True and r.json()["farm_id"] is None
    one = post(ops, "/api/platform/announcements/", {"text": "Just for Alpha", "farm_id": farm.pk})
    assert one.json()["farm"] == "Alpha Farm"
    for bad in (
        {"text": "hi"}, {"text": "x" * 301}, {"text": "fine text", "farm_id": 99999},
        {"text": "fine text", "starts_at": "bad"},
        {"text": "fine text", "starts_at": "2027-01-02T00:00:00Z", "ends_at": "2027-01-01T00:00Z"},
    ):  # fmt: skip
        assert post(ops, "/api/platform/announcements/", bad).status_code == 400, bad
    ended = post(ops, f"/api/platform/announcements/{r.json()['id']}/end/")
    assert ended.status_code == 200 and ended.json()["live"] is False
    assert post(ops, f"/api/platform/announcements/{r.json()['id']}/end/").status_code == 400
    assert post(ops, "/api/platform/announcements/99999/end/").status_code == 404
    assert Announcement.objects.count() == 2
    assert PlatformAuditEvent.objects.filter(action__startswith="announcement.").count() == 3


def test_platform_audit_is_filterable_and_paged(ops: Client, farm: Farm) -> None:
    for i in range(4):
        post(ops, "/api/platform/announcements/", {"text": f"Notice number {i}"})
    out = get(ops, "/api/platform/audit/?action=announcement&page_size=3").json()
    assert out["total"] == 4 and out["pages"] == 2 and len(out["rows"]) == 3
    assert out["rows"][0]["actor"] == "ops1" and out["rows"][0]["id"] > out["rows"][1]["id"]
    page2 = get(ops, "/api/platform/audit/?action=announcement&page_size=3&page=2").json()
    assert len(page2["rows"]) == 1
    assert (
        get(ops, "/api/platform/audit/?action=announcement&page=99&page_size=3").json()["page"] == 2
    )
    assert get(ops, "/api/platform/audit/?page=abc").status_code == 200
    today = timezone.now().date().isoformat()
    assert get(ops, f"/api/platform/audit/?from={today}&to={today}").json()["total"] >= 4
    assert get(ops, "/api/platform/audit/?from=2000-01-01&to=2000-01-02").json()["total"] == 0
    farm_events = get(ops, f"/api/platform/audit/?farm={farm.pk}").json()
    assert all(r["farm"] == "Alpha Farm" for r in farm_events["rows"])


def test_health_summarises_the_platform(ops: Client, farm: Farm) -> None:
    ServerError.objects.create(route="/api/x/", status=500)
    h = get(ops, "/api/platform/health/").json()
    assert h["database"] == "ok" and h["farms"] == 1 and h["farms_by_state"] == {"trial": 1}
    assert h["last_migration"] and h["server_errors_24h"] == 1 and h["server_errors_1h"] == 1
    assert h["last_backup"] is None and h["open_support_grants"] == 0
    assert "No backup recorded" in h["backup_note"]


def test_server_errors_are_counted_without_bodies() -> None:
    from django.http import HttpResponse

    mw = ServerErrorLogMiddleware(lambda r: HttpResponse(status=502))
    mw(RequestFactory().post("/api/sales/", data="secret-body", content_type="text/plain"))
    err = ServerError.objects.get()
    assert (err.route, err.status) == ("/api/sales/", 502)
    ServerErrorLogMiddleware(lambda r: HttpResponse(status=200))(RequestFactory().get("/ok/"))
    assert ServerError.objects.count() == 1
    mw.process_exception(RequestFactory().get("/boom/"), RuntimeError("x"))
    assert ServerError.objects.count() == 2


# --- FR-PL1: the console never reads a farm's business data -----------------------------------

FARM_APPS = {
    "ledger", "masters", "sales", "purchases", "cash", "expenses", "documents", "approvals",
    "reports", "audit", "partners", "inventory", "returns",
}  # fmt: skip


def test_the_console_code_imports_no_business_app() -> None:
    folder = Path(__file__).resolve().parents[2] / "apps" / "console"
    seen: set[str] = set()
    for path in folder.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            mods = []
            if isinstance(node, ast.ImportFrom) and node.module:
                mods = [node.module]
            elif isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            for mod in mods:
                parts = mod.split(".")
                if parts[0] == "apps" and len(parts) > 1 and parts[1] in FARM_APPS:
                    seen.add(f"{path.name}: {mod}")
    assert not seen, seen


def test_every_route_works_with_no_farm_selected_and_sees_no_farm_rows(
    ops: Client, farm: Farm
) -> None:
    """Under the restricted login with no ``app.farm_id`` any farm-table read would return
    nothing or fail; the whole console still answers, from platform tables alone."""
    f2 = provision_farm(name="Beta Farm", address="betafarm", owner_username="boss3").farm
    assert {r["name"] for r in get(ops, "/api/platform/farms/").json()} == {"Alpha Farm", f2.name}
    for url in GET_URLS:
        assert get(ops, url).status_code == 200, url


def test_record_backup_feeds_the_health_page(ops: Client, tmp_path: Path) -> None:
    from io import StringIO

    from django.core.management import call_command
    from django.core.management.base import CommandError

    from apps.console.models import BackupRun

    f = tmp_path / "dump.sql"
    f.write_bytes(b"-- dump --\n" * 50)
    out = StringIO()
    call_command("record_backup", file=str(f), note="copied to D:/usb", stdout=out)
    assert "Backup recorded" in out.getvalue()
    h = get(ops, "/api/platform/health/").json()
    assert h["last_backup"] and h["last_backup_size"] == f.stat().st_size
    assert h["backup_note"] == "Backup is recent."
    BackupRun.objects.update(at=timezone.now() - datetime.timedelta(hours=48))
    assert "older than 36 hours" in get(ops, "/api/platform/health/").json()["backup_note"]
    empty = tmp_path / "empty.sql"
    empty.write_bytes(b"")
    with pytest.raises(CommandError, match="missing or empty"):
        call_command("record_backup", file=str(empty), stdout=StringIO())
    assert BackupRun.objects.count() == 1
