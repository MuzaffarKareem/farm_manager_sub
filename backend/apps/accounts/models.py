from __future__ import annotations

import uuid
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models

from apps.farms.models import FarmOwned


class PersonManager(BaseUserManager["Person"]):
    use_in_migrations = False

    def create_person(self, password: str | None = None, **extra: Any) -> Person:
        person = self.model(login_name=uuid.uuid4().hex, **extra)
        person.set_password(password)
        person.save(using=self._db)
        return person

    def create_operator(self, login_name: str, password: str, **extra: Any) -> Person:
        person = self.model(login_name=login_name, is_platform=True, **extra)
        person.set_password(password)
        person.save(using=self._db)
        return person


class Person(AbstractBaseUser):
    """One login identity. Platform table. Nobody types ``login_name`` on a farm address."""

    login_name = models.CharField(max_length=64, unique=True)
    email = models.EmailField(blank=True)
    display_name = models.CharField(max_length=150, blank=True)
    is_active = models.BooleanField(default=True)
    is_platform = models.BooleanField(default=False)
    date_joined = models.DateTimeField(auto_now_add=True)

    USERNAME_FIELD = "login_name"
    objects = PersonManager()

    # Django admin (platform address only) needs these.
    @property
    def is_staff(self) -> bool:
        return self.is_platform and self.is_active

    @property
    def is_superuser(self) -> bool:
        return self.is_platform and self.is_active

    def has_perm(self, perm: str, obj: object | None = None) -> bool:
        return self.is_superuser

    def has_module_perms(self, app_label: str) -> bool:
        return self.is_superuser


class Membership(FarmOwned):
    """A person in a farm: role and the farm username they type (FR-U-1, FR-U-2)."""

    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        ADMIN = "admin", "Admin"

    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="memberships")
    role = models.CharField(max_length=10, choices=Role.choices)
    farm_username = models.CharField(max_length=50)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            # Username is unique inside one farm only (FR-T14, FR-U-2).
            models.UniqueConstraint(
                fields=["farm", "farm_username"], name="membership_farm_username_uniq"
            ),
            models.UniqueConstraint(fields=["farm", "person"], name="membership_farm_person_uniq"),
            # Exactly one Owner per farm (FR-T15, FR-U-9).
            models.UniqueConstraint(
                fields=["farm"],
                condition=models.Q(role="owner"),
                name="membership_one_owner_per_farm",
            ),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.farm_username = self.farm_username.strip().lower()
        super().save(*args, **kwargs)
