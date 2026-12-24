from __future__ import annotations

from django.test import Client

from apps.accounts.models import Membership, Person, Role, RolePermission
from apps.farms.context import farm_context
from apps.farms.models import Farm

PASSWORD = "correct-horse-1"
A, B = "farm-a.localhost", "farm-b.localhost"


def sign_in(host: str, username: str, password: str = PASSWORD) -> Client:
    client = Client()
    response = client.post(
        "/api/auth/login/",
        {"username": username, "password": password},
        content_type="application/json",
        HTTP_HOST=host,
    )
    assert response.status_code == 200, response.content
    return client


def custom_member(farm: Farm, username: str, codes: list[str]) -> Person:
    person = Person.objects.create_person(password=PASSWORD)
    with farm_context(farm):
        role = Role.objects.create(name=f"role-{username}")
        for code in codes:
            RolePermission.objects.create(role=role, code=code)
        Membership.objects.create(
            person=person, role="custom", custom_role=role, farm_username=username
        )
    return person
