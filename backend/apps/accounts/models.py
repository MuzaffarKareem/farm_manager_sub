from __future__ import annotations

import uuid
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.utils import timezone

from apps.accounts.codes import OWNER_ONLY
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
    # Set when the operator made the first password: it must be replaced before anything else.
    must_change_password = models.BooleanField(default=False)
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


class PersonFarm(models.Model):
    """Which farms a person is an active member of. Platform table: no farm RLS, so it can answer
    "does this person use more than one farm?" without leaving the current farm (FR-U-6, FR-U-3).
    Kept in step by ``Membership.save`` and nothing else; it is on the explicit platform list in
    ``apps/core/db_constraints.py``."""

    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="farm_links")
    farm = models.ForeignKey("farms.Farm", on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["person", "farm"], name="accounts_personfarm_uniq")
        ]

    def __str__(self) -> str:
        return f"{self.person_id} in {self.farm_id}"


class Role(FarmOwned):
    """A custom role built by the Owner from permission codes (FR-U-13). Owner and Admin are
    built in and have no row here."""

    name = models.CharField(max_length=60)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "name"], name="accounts_role_farm_name_uniq"),
        ]

    def __str__(self) -> str:
        return self.name

    def codes(self) -> frozenset[str]:
        return frozenset(self.permissions.values_list("code", flat=True))


class RolePermission(FarmOwned):
    """One ticked code of a custom role. The database refuses the Owner-only codes."""

    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="permissions")
    code = models.CharField(max_length=60)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["farm", "role", "code"], name="accounts_roleperm_farm_role_code_uniq"
            ),
            models.CheckConstraint(
                condition=~models.Q(code__in=OWNER_ONLY),
                name="accounts_roleperm_never_owner_only",
            ),
        ]


class Membership(FarmOwned):
    """A person in a farm: role and the farm username they type (FR-U-1, FR-U-2)."""

    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        ADMIN = "admin", "Admin"
        CUSTOM = "custom", "Custom role"

    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="memberships")
    role = models.CharField(max_length=10, choices=Role.choices)
    custom_role = models.ForeignKey(
        "accounts.Role", null=True, blank=True, on_delete=models.PROTECT, related_name="members"
    )
    farm_username = models.CharField(max_length=50)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            # A custom role is set exactly when the role is "custom" (decision 1).
            models.CheckConstraint(
                condition=(models.Q(role="custom", custom_role__isnull=False))
                | (~models.Q(role="custom") & models.Q(custom_role__isnull=True)),
                name="membership_custom_role_iff_custom",
            ),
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
        # Keep the platform list of a person's farms in step (active memberships only).
        if self.is_active:
            PersonFarm.objects.get_or_create(person_id=self.person_id, farm_id=self.farm_id)
        else:
            PersonFarm.objects.filter(person_id=self.person_id, farm_id=self.farm_id).delete()
        from apps.accounts.seats import refresh_people  # the platform's people counter

        refresh_people(self.farm_id)


class Invitation(FarmOwned):
    """A one-use code the Owner reads out to a new person (FR-U-7, D12: no e-mail in v1).

    Only a hash of the code is stored. The code never appears again after it was created."""

    role = models.CharField(max_length=10, choices=Membership.Role.choices)
    custom_role = models.ForeignKey(
        Role, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    code_hash = models.CharField(max_length=64)
    created_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_by = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["farm", "code_hash"], name="invitation_farm_code_uniq"),
            # An invitation never makes an Owner; a custom role is set exactly for "custom".
            models.CheckConstraint(
                condition=(models.Q(role="admin", custom_role__isnull=True))
                | (models.Q(role="custom", custom_role__isnull=False)),
                name="invitation_role_valid",
            ),
        ]


class SignInFailure(FarmOwned):
    """One refused sign-in (or refused invitation code) in this farm, kept only long enough to
    count recent failures per farm username and per address (FR-U-10)."""

    kind = models.CharField(max_length=10)  # "signin" or "join"
    username = models.CharField(max_length=50, blank=True)
    address = models.CharField(max_length=45, blank=True)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [
            models.Index(fields=["farm", "kind", "username", "at"], name="signinfail_user_idx"),
            models.Index(fields=["farm", "kind", "address", "at"], name="signinfail_addr_idx"),
        ]


class SupportAccessGrant(models.Model):
    """The Owner lets the platform operator look at this farm, read-only, for a set time
    (SRS 17.7). Platform table: the operator reads it from the platform address, so it carries a
    farm column but no row-level security (explicit entry in ``PLATFORM_TABLES_WITH_FARM_ID``)."""

    farm = models.ForeignKey("farms.Farm", on_delete=models.PROTECT, related_name="+")
    granted_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["farm", "-ends_at"], name="supportgrant_farm_idx")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ends_at__gt=models.F("starts_at")),
                name="supportgrant_ends_after_start",
            )
        ]

    def __str__(self) -> str:
        return f"support for farm {self.farm_id} until {self.ends_at:%Y-%m-%d %H:%M}"


class TwoStep(models.Model):
    """A person's authenticator (FR-U-11). Platform table, one row per person, no farm column.

    The same person signs in the same way on every farm. ``confirmed_at`` stays empty until the
    person has typed one valid code, so a half-finished set-up never locks anyone out. Backup codes
    are stored only as hashes and each works once. ``last_step`` stops a code being used twice."""

    person = models.OneToOneField(Person, on_delete=models.CASCADE, related_name="two_step")
    secret = models.CharField(max_length=64)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    backup_hashes = models.JSONField(default=list)
    last_step = models.BigIntegerField(default=0)

    def __str__(self) -> str:
        return f"two-step for person {self.person_id}"
