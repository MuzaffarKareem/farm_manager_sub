"""Custom roles in the database (decision 1): Owner-only codes are refused by a check constraint
even for raw SQL, a custom role is set exactly when the role is "custom", a membership can never
point at another farm's role, and a role change shows on the person's next request."""

from __future__ import annotations

import pytest
from django.db import IntegrityError, connection, transaction
from django.test import Client

from apps.accounts.codes import ADMIN_CODES, ALL_CODES, GRANTABLE, OWNER_ONLY, codes_for_role
from apps.accounts.models import Membership, Person, Role, RolePermission
from apps.farms.context import farm_context
from apps.farms.models import Farm
from tests.conftest import make_member

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]
PASSWORD = "correct-horse-1"


def test_code_sets_follow_appendix_a() -> None:
    assert set(OWNER_ONLY).isdisjoint(GRANTABLE)
    assert ADMIN_CODES == set(GRANTABLE) and "data.export" not in ADMIN_CODES
    assert codes_for_role("owner") == ALL_CODES
    assert codes_for_role("admin") == ADMIN_CODES
    # A custom role never receives an Owner-only code, even if one were stored.
    assert codes_for_role("custom", frozenset({"sales.view", "approvals.decide"})) == {"sales.view"}


@pytest.mark.parametrize("code", OWNER_ONLY)
def test_database_refuses_owner_only_codes(farm_a: Farm, code: str) -> None:
    with farm_context(farm_a):
        role = Role.objects.create(name="Clerk")
        with pytest.raises(IntegrityError), transaction.atomic():
            RolePermission.objects.create(role=role, code=code)
        # Raw SQL gets the same answer: the rule lives in the database.
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cur:
            cur.execute(
                "INSERT INTO accounts_rolepermission (farm_id, role_id, code) VALUES (%s, %s, %s)",
                [farm_a.pk, role.pk, code],
            )
        assert RolePermission.objects.count() == 0


def test_custom_role_is_set_exactly_when_role_is_custom(farm_a: Farm) -> None:
    with farm_context(farm_a):
        role = Role.objects.create(name="Clerk")
        person = Person.objects.create_person(password=PASSWORD)
        with pytest.raises(IntegrityError), transaction.atomic():
            Membership.objects.create(person=person, role="custom", farm_username="x")
        with pytest.raises(IntegrityError), transaction.atomic():
            Membership.objects.create(
                person=person, role="admin", custom_role=role, farm_username="y"
            )
        ok = Membership.objects.create(
            person=person, role="custom", custom_role=role, farm_username="z"
        )
        assert ok.custom_role_id == role.pk


def test_membership_cannot_point_at_another_farms_role(farm_a: Farm, farm_b: Farm) -> None:
    with farm_context(farm_b):
        foreign = Role.objects.create(name="B role")
    person = Person.objects.create_person(password=PASSWORD)
    with farm_context(farm_a):
        assert not Role.objects.filter(pk=foreign.pk).exists()  # row-level security hides it
        with pytest.raises(IntegrityError), transaction.atomic():
            Membership.objects.create(
                person=person, role="custom", custom_role_id=foreign.pk, farm_username="mole"
            )


def test_role_names_are_unique_per_farm_only(farm_a: Farm, farm_b: Farm) -> None:
    with farm_context(farm_a):
        Role.objects.create(name="Clerk")
        with pytest.raises(IntegrityError), transaction.atomic():
            Role.objects.create(name="Clerk")
    with farm_context(farm_b):
        Role.objects.create(name="Clerk")


def _login(host: str, user: str) -> Client:
    client = Client()
    r = client.post(
        "/api/auth/login/",
        {"username": user, "password": PASSWORD},
        content_type="application/json",
        HTTP_HOST=host,
    )
    assert r.status_code == 200
    return client


def test_a_role_change_shows_on_the_next_request(farm_a: Farm) -> None:
    make_member(farm_a, "owner", role="owner")
    person = Person.objects.create_person(password=PASSWORD)
    with farm_context(farm_a):
        role = Role.objects.create(name="Clerk")
        RolePermission.objects.create(role=role, code="sales.view")
        Membership.objects.create(
            person=person, role="custom", custom_role=role, farm_username="clerk"
        )
    client = _login("farm-a.localhost", "clerk")
    host = "farm-a.localhost"
    assert client.get("/api/sales/invoices/", HTTP_HOST=host).status_code == 200
    assert client.get("/api/payments/", HTTP_HOST=host).status_code == 403
    with farm_context(farm_a):
        RolePermission.objects.create(role=role, code="payments.view")
    assert client.get("/api/payments/", HTTP_HOST=host).status_code == 200
    with farm_context(farm_a):
        RolePermission.objects.filter(role=role, code="sales.view").delete()
    assert client.get("/api/sales/invoices/", HTTP_HOST=host).status_code == 403
    with farm_context(farm_a):
        Role.objects.filter(pk=role.pk).update(is_active=False)
    assert client.get("/api/payments/", HTTP_HOST=host).status_code == 403


def test_a_farm_can_never_have_two_owners(farm_a: Farm) -> None:
    """FR-U-9, SRS 22.4: exactly one Owner per farm, by a partial unique index."""
    make_member(farm_a, "owner", role="owner")
    second = Person.objects.create_person(password=PASSWORD)
    with farm_context(farm_a):
        with pytest.raises(IntegrityError), transaction.atomic():
            Membership.objects.create(person=second, role="owner", farm_username="usurper")
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cur:
            cur.execute(
                "INSERT INTO accounts_membership "
                "(farm_id, person_id, role, farm_username, is_active) "
                "VALUES (%s, %s, 'owner', 'usurper2', true)",
                [farm_a.pk, second.pk],
            )
        assert Membership.objects.filter(role="owner").count() == 1
