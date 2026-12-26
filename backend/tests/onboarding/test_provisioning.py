"""M9a: addresses, ``provision_farm()`` all-or-nothing, the forced first password, and the
golden template (SRS 19.2, FR-O1, FR-O2, FR-L1; M9 acceptance: template equals seeded data)."""

from __future__ import annotations

import json
from io import StringIO
from typing import Any

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client

from apps.accounts.models import Membership, Person
from apps.audit.models import AuditEvent
from apps.farms.context import farm_context
from apps.farms.golden import describe_current_farm, load_golden, template_problems
from apps.farms.models import Farm, FarmDomain, FarmProfile
from apps.farms.starter import apply_starter_template
from apps.onboarding import provisioning
from apps.onboarding.addresses import AddressError, clean_label, host_for
from apps.onboarding.provisioning import ProvisionError, provision_farm
from apps.subscriptions.models import PlatformAuditEvent, Subscription
from tests.conftest import make_farm

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]

GOOD = {
    "name": "Green Valley Eggs",
    "address": "greenvalley",
    "owner_username": "farmer1",
    "owner_password": "a-long-first-password-7",
}


def made(**over: Any) -> Any:
    return provision_farm(**{**GOOD, **over})


def counts() -> tuple[int, int, int, int, int]:
    return (
        Farm.objects.count(),
        FarmDomain.objects.count(),
        Person.objects.count(),
        Subscription.objects.count(),
        PlatformAuditEvent.objects.count(),
    )


def post(c: Client, url: str, data: Any, host: str) -> Any:
    return c.post(url, json.dumps(data), content_type="application/json", HTTP_HOST=host)


# --- addresses ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "label", ["abc", "green-valley", "farm42", "a1b", "x" * 40, " Mixed-Case "]
)
def test_good_labels(label: str) -> None:
    assert clean_label(label) == label.strip().lower()


@pytest.mark.parametrize(
    "label",
    ["", "ab", "x" * 41, "-abc", "abc-", "a--b", "a_b", "a.b", "a b", "ünï", "www", "api", "admin",
     "platform", "app", "static", "mail", "support", "console", "WWW", "localhost"],
)  # fmt: skip
def test_bad_or_reserved_labels(label: str) -> None:
    with pytest.raises(AddressError):
        clean_label(label)


def test_host_uses_the_configured_suffix(settings: Any) -> None:
    settings.FARM_DOMAIN_SUFFIX = "Eggs.Example"
    assert host_for("green") == "green.eggs.example"


def test_the_platform_hosts_own_name_is_reserved(settings: Any) -> None:
    settings.PLATFORM_HOSTS = ["ops.example.com"]
    with pytest.raises(AddressError):
        clean_label("ops")


# --- provisioning -------------------------------------------------------------------------------


def test_a_farm_is_made_whole() -> None:
    result = made(
        owner_display_name="Fatima",
        time_zone="Asia/Karachi",
        currency_label="PKR",
        phone="0300-1234567",
        street="Plot 4, Lahore",
    )
    farm = result.farm
    assert result.host == "greenvalley.localhost" and result.password is None
    assert (farm.name, farm.time_zone, farm.currency_label) == (
        "Green Valley Eggs",
        "Asia/Karachi",
        "PKR",
    )
    assert FarmDomain.objects.get(farm=farm).host == "greenvalley.localhost"
    sub = Subscription.objects.get(farm=farm)
    assert sub.state == "trial" and sub.plan.code == "trial"
    with farm_context(farm):
        owner = Membership.objects.get()
        assert (owner.role, owner.farm_username, owner.person.display_name) == (
            "owner",
            "farmer1",
            "Fatima",
        )
        assert owner.person.must_change_password is True
        profile = FarmProfile.objects.get()
        assert (profile.phone, profile.address) == ("0300-1234567", "Plot 4, Lahore")
        log = AuditEvent.objects.get(action="farm.provisioned")
        assert log.after["address"] == "greenvalley.localhost" and log.after["owner"] == "farmer1"
        assert "password" not in json.dumps(log.after)
    plat = PlatformAuditEvent.objects.get(action="farm.provisioned")
    assert plat.farm_id == farm.pk and "password" not in json.dumps(plat.after)
    from apps.subscriptions.models import FarmUsage

    assert FarmUsage.objects.get(farm=farm).people == 1


def test_the_operator_is_named_in_both_logs() -> None:
    op = Person.objects.create_operator("ops1", "correct-horse-1")
    result = made(operator=op)
    assert PlatformAuditEvent.objects.get(action="farm.provisioned").actor_id == op.pk
    with farm_context(result.farm):
        assert AuditEvent.objects.get(action="farm.provisioned").actor_id == op.pk


def test_a_generated_password_is_strong_shown_once_and_only_hashed() -> None:
    first, second = made(owner_password=None), made(address="second", owner_password="")
    assert first.password and second.password and first.password != second.password
    assert len(first.password) == 16
    for farm, secret in ((first.farm, first.password),):
        with farm_context(farm):
            assert Membership.objects.get().person.check_password(secret)
            assert first.password not in json.dumps(
                list(AuditEvent.objects.values_list("after", flat=True)), default=str
            )


@pytest.mark.parametrize(
    ("over", "message"),
    [
        ({"name": "x"}, "name"),
        ({"name": ""}, "name"),
        ({"address": "www"}, "reserved"),
        ({"address": "a"}, "3 to 40"),
        ({"owner_username": "a"}, "Username"),
        ({"owner_username": "Bad Name"}, "Username"),
        ({"owner_password": "short"}, "short"),
        ({"owner_password": "password1234"}, "common"),
        ({"time_zone": "Mars/Base"}, "time zone"),
        ({"currency_label": "TOOLONGLABEL"}, "currency"),
    ],
)
def test_bad_input_creates_nothing(over: dict[str, Any], message: str) -> None:
    before = counts()
    with pytest.raises(ProvisionError, match=f"(?i){message}"):
        made(**over)
    assert counts() == before


def test_an_address_in_use_is_refused_and_leaves_nothing() -> None:
    made()
    before = counts()
    with pytest.raises(ProvisionError, match="already taken"):
        made(owner_username="someoneelse")
    assert counts() == before


def test_a_failure_in_the_last_step_undoes_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    before = counts()

    def boom(*a: Any, **k: Any) -> None:
        raise RuntimeError("template broke")

    monkeypatch.setattr(provisioning, "apply_starter_template", boom)
    with pytest.raises(RuntimeError):
        made()
    assert counts() == before
    assert not Membership.all_farms.exists() and not AuditEvent.all_farms.exists()


def test_a_failure_while_logging_undoes_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    before = counts()

    def boom(*a: Any, **k: Any) -> None:
        raise RuntimeError("log broke")

    monkeypatch.setattr(provisioning.subscriptions, "platform_audit", boom)
    with pytest.raises(RuntimeError):
        made()
    assert counts() == before
    assert not Membership.all_farms.exists() and not FarmProfile.all_farms.exists()


def test_two_provisioned_farms_are_separate_worlds() -> None:
    a, b = made(), made(name="Other", address="other", owner_username="boss2")
    for farm in (a.farm, b.farm):
        with farm_context(farm):
            assert Membership.objects.count() == 1
            assert describe_current_farm() == load_golden()
    with farm_context(a.farm):
        assert Membership.objects.get().farm_username == "farmer1"
    with farm_context(b.farm):
        assert Membership.objects.get().farm_username == "boss2"


# --- the forced first password ------------------------------------------------------------------


def test_the_owner_must_replace_the_first_password_before_anything_else() -> None:
    result = made()
    host = result.host
    c = Client()
    assert (
        post(
            c, "/api/auth/login/", {"username": "farmer1", "password": GOOD["owner_password"]}, host
        ).status_code
        == 200
    )
    me = c.get("/api/auth/me/", HTTP_HOST=host).json()
    assert me["must_change_password"] is True and me["role"] == "owner"
    for url in (
        "/api/masters/customers/",
        "/api/users/",
        "/api/subscription/",
        "/api/cash/accounts/",
    ):
        r = c.get(url, HTTP_HOST=host)
        assert r.status_code == 403 and r.json()["must_change_password"] is True, url
    assert post(c, "/api/masters/customers/", {"name": "x"}, host).status_code == 403
    same = post(
        c,
        "/api/auth/change-password/",
        {"current_password": GOOD["owner_password"], "new_password": GOOD["owner_password"]},
        host,
    )
    assert same.status_code == 400  # must be a different password
    ok = post(
        c,
        "/api/auth/change-password/",
        {"current_password": GOOD["owner_password"], "new_password": "my-own-new-pass-42"},
        host,
    )
    assert ok.status_code == 200, ok.content
    assert c.get("/api/auth/me/", HTTP_HOST=host).json()["must_change_password"] is False
    assert c.get("/api/masters/customers/", HTTP_HOST=host).status_code == 200
    with farm_context(result.farm):
        assert Membership.objects.get().person.must_change_password is False


def test_a_signed_in_owner_can_still_sign_out_while_the_flag_is_on() -> None:
    result = made()
    c = Client()
    post(
        c,
        "/api/auth/login/",
        {"username": "farmer1", "password": GOOD["owner_password"]},
        result.host,
    )
    assert post(c, "/api/auth/logout/", {}, result.host).status_code == 200


# --- the golden template ------------------------------------------------------------------------


def test_the_golden_file_holds_what_the_srs_promises() -> None:
    g = load_golden()
    assert ["1010", "Farm Cash"] in g["accounts"]
    assert ["Farm Cash", "farm_cash"] in g["financial_accounts"]
    assert {
        "Feed",
        "Medicine & Vaccines",
        "Labour & Salaries",
        "Transport",
        "Utilities",
        "Repairs & Maintenance",
    } <= {h[0] for h in g["expense_heads"]}
    assert {u[0] for u in g["units"]} == {"box", "tray", "egg", "bag"}
    assert {"Eggs", "Feed"} == set(g["categories"])
    assert {i[0] for i in g["items"]} >= {"Feed Bags", "L1", "L4", "Starter", "Dirty", "Broken"}
    assert g["walk_in_customers"] == ["Walk-in customer"]


def test_a_new_farm_equals_the_template_exactly() -> None:
    farm = made().farm
    with farm_context(farm):
        assert describe_current_farm() == load_golden()
        assert template_problems(exact=True) == []


def test_every_farm_holds_the_whole_template() -> None:
    """FR-L1: the test runs against every farm, new or old, however it was made."""
    ours = made().farm
    old = make_farm("Old farm", "old.localhost")  # made by hand, template applied later
    with farm_context(old):
        apply_starter_template()
    bare = make_farm("Bare", "bare.localhost")  # never got the template
    for farm, ok in ((ours, True), (old, True), (bare, False)):
        with farm_context(farm):
            assert (template_problems(exact=False) == []) is ok, farm.name


def test_an_older_farm_may_hold_more_but_a_new_one_may_not() -> None:
    from apps.masters.models import ItemCategory

    farm = made().farm
    with farm_context(farm):
        ItemCategory.objects.create(name="Extra")
        assert template_problems(exact=False) == []
        assert any("unexpected" in p for p in template_problems(exact=True))


def test_a_missing_starter_row_is_reported() -> None:
    from apps.ledger.models import Account

    farm = made().farm
    with farm_context(farm):
        Account.objects.filter(code="1020").update(name="Renamed")
        problems = template_problems(exact=False)
    assert problems and "accounts" in problems[0]


def test_check_template_command_passes_and_fails() -> None:
    made()
    out = StringIO()
    call_command("check_template", stdout=out)
    assert "contains the starter template" in out.getvalue()
    make_farm("Bare", "bare.localhost")
    with pytest.raises(CommandError, match="missing starter data"):
        call_command("check_template", stdout=StringIO(), stderr=StringIO())


# --- the command --------------------------------------------------------------------------------


def test_command_creates_a_farm_and_shows_a_generated_password_once() -> None:
    out = StringIO()
    call_command(
        "provision_farm", name="Cmd Farm", address="cmdfarm", owner="cmdowner",
        time_zone="UTC", stdout=out,
    )  # fmt: skip
    text = out.getvalue()
    assert (
        "Farm created: Cmd Farm at cmdfarm.localhost" in text and "Owner username: cmdowner" in text
    )
    secret = text.split("must change it): ")[1].strip()
    assert len(secret) == 16
    farm = FarmDomain.objects.get(host="cmdfarm.localhost").farm
    with farm_context(farm):
        assert Membership.objects.get().person.check_password(secret)


def test_command_with_a_typed_password_does_not_echo_it_and_reports_errors() -> None:
    out = StringIO()
    call_command(
        "provision_farm", name="Typed Farm", address="typedfarm", owner="typedowner",
        password="typed-first-password-3", stdout=out,
    )  # fmt: skip
    assert "typed-first-password-3" not in out.getvalue()
    with pytest.raises(CommandError, match="already taken"):
        call_command(
            "provision_farm", name="Again", address="typedfarm", owner="another1",
            stdout=StringIO(),
        )  # fmt: skip
