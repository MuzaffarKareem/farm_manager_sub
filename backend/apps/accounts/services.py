"""People and roles of one farm (SRS 17). Every change is audited with before and after
(FR-U-17); the Owner-only rules are checked here again whatever the screen allowed (FR-U-14)."""

from __future__ import annotations

import datetime
import hashlib
import re
import secrets
from typing import Any

from django.contrib.auth.password_validation import validate_password
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.codes import ASSIGNABLE, OWNER_ONLY
from apps.accounts.features import has_feature
from apps.accounts.seats import require_seat
from apps.approvals.services import NotOwner, require_owner
from apps.audit import services as audit
from apps.farms.context import activated, require_farm_id
from apps.farms.models import Farm, FarmDomain
from apps.subscriptions.guards import read_only_reason, require_writable

from .models import Invitation, Membership, Person, PersonFarm, Role, RolePermission

_USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,49}$")


class NotMember(Exception):
    """The caller is not an active member of this farm."""


class UserError(Exception):
    """A rule about people or roles was broken; the message is shown to the user."""


INVITATION_DAYS = 7
_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # no 0/O, 1/I/L: read aloud without mistakes
INVALID_INVITATION = "This invitation code is not valid."  # one message for every failure

__all__ = [
    "INVALID_INVITATION",
    "NotMember",
    "NotOwner",
    "UserError",
    "accept_invitation",
    "add_user",
    "change_own_password",
    "change_role",
    "create_invitation",
    "join_with_invitation",
    "revoke_invitation",
    "create_role",
    "link_partner",
    "require_member",
    "reset_password",
    "set_active",
    "transfer_ownership",
    "update_role",
]


def require_member(actor: Any) -> None:
    """Any active member of the current farm."""
    require_writable()  # first line of every write (SRS 18.4)
    if actor is None or not getattr(actor, "pk", None):
        raise NotMember("Sign in as a member of this farm")
    if not Membership.objects.filter(person=actor, is_active=True).exists():
        raise NotMember("Sign in as a member of this farm")


# --- helpers ------------------------------------------------------------------------------------


def _membership(pk: Any) -> Membership:
    try:
        return Membership.objects.select_related("person", "custom_role").get(pk=pk)
    except (Membership.DoesNotExist, ValueError, TypeError) as exc:
        raise UserError("That person was not found") from exc


def clean_username(raw: Any) -> str:
    """The farm username rule, for code outside this module (provisioning)."""
    username = str(raw or "").strip().lower()
    if not _USERNAME.match(username):
        raise UserError(
            "Username: 3 to 50 letters, numbers, dots, dashes or underscores, starting with a "
            "letter or number"
        )
    return username


def check_new_password(password: Any, username: str, display_name: str = "") -> str:
    return _check_password(password, username, display_name)


def _check_password(password: Any, username: str, display_name: str = "") -> str:
    if not isinstance(password, str) or not password:
        raise UserError("Enter a password")
    try:
        validate_password(password, user=Person(login_name=username, display_name=display_name))
    except ValidationError as exc:
        raise UserError(" ".join(exc.messages)) from exc
    return password


def _snapshot(m: Membership) -> dict[str, Any]:
    return {
        "farm_username": m.farm_username,
        "role": m.role,
        "custom_role": m.custom_role.name if m.custom_role else None,
        "is_active": m.is_active,
    }


def end_sessions(person: Person, farm_id: int) -> int:
    """Sign the person out of THIS farm everywhere (sessions are host-only and carry farm_id)."""
    ended = 0
    for session in Session.objects.filter(expire_date__gt=timezone.now()):
        data = session.get_decoded()
        if str(data.get("_auth_user_id")) == str(person.pk) and data.get("farm_id") == farm_id:
            session.delete()
            ended += 1
    return ended


def _role_for(role: Any, custom_role_id: Any) -> tuple[str, Role | None]:
    if role == Membership.Role.OWNER:
        raise UserError("Ownership moves with 'Transfer ownership', not by choosing a role")
    if role == Membership.Role.ADMIN:
        return Membership.Role.ADMIN, None
    if role == Membership.Role.CUSTOM:
        _gate()
        try:
            custom = Role.objects.get(pk=custom_role_id, is_active=True)
        except (Role.DoesNotExist, ValueError, TypeError) as exc:
            raise UserError("Choose one of the farm's active custom roles") from exc
        return Membership.Role.CUSTOM, custom
    raise UserError("Role must be admin or custom")


# --- people -------------------------------------------------------------------------------------


def add_user(
    *,
    actor: Any,
    farm_username: Any,
    password: Any,
    role: Any,
    custom_role_id: Any = None,
    display_name: Any = "",
) -> Membership:
    """The Owner adds a new person and hands over a first password (FR-U-5, D12)."""
    require_owner(actor)
    require_seat()
    username = str(farm_username or "").strip().lower()
    if not _USERNAME.match(username):
        raise UserError(
            "Username: 3 to 50 letters, numbers, dots, dashes or underscores, starting with a "
            "letter or number"
        )
    name = str(display_name or "").strip()[:150]
    secret = _check_password(password, username, name)
    kind, custom = _role_for(role, custom_role_id)
    if Membership.objects.filter(farm_username=username).exists():
        raise UserError("That username is already used in this farm")
    try:
        with transaction.atomic():
            person = Person.objects.create_person(password=secret, display_name=name)
            membership = Membership.objects.create(
                person=person, role=kind, custom_role=custom, farm_username=username
            )
    except IntegrityError as exc:
        raise UserError("That username is already used in this farm") from exc
    audit.record(actor, "user.add", "Membership", membership.pk, None, _snapshot(membership))
    return membership


def change_role(
    *, actor: Any, membership_id: Any, role: Any, custom_role_id: Any = None
) -> Membership:
    require_owner(actor)
    membership = _membership(membership_id)
    if membership.role == Membership.Role.OWNER:
        raise UserError("The Owner's role changes only by transferring ownership")
    before = _snapshot(membership)
    kind, custom = _role_for(role, custom_role_id)
    membership.role, membership.custom_role = kind, custom
    membership.save()
    audit.record(
        actor, "user.role_change", "Membership", membership.pk, before, _snapshot(membership)
    )
    return membership


def set_active(*, actor: Any, membership_id: Any, active: bool) -> Membership:
    """Deactivate or reactivate a membership. Nothing is deleted; audit keeps the name."""
    require_owner(actor)
    membership = _membership(membership_id)
    if membership.role == Membership.Role.OWNER and not active:
        raise UserError("The Owner cannot be deactivated; transfer ownership first")
    if active and not membership.is_active:
        require_seat()  # coming back takes a seat again
    before = _snapshot(membership)
    membership.is_active = active
    membership.save()
    if not active:
        end_sessions(membership.person, membership.farm_id)
    audit.record(
        actor,
        "user.deactivate" if not active else "user.reactivate",
        "Membership",
        membership.pk,
        before,
        _snapshot(membership),
    )
    return membership


def reset_password(*, actor: Any, membership_id: Any, password: Any) -> None:
    """Owner sets a new password for a person who uses only this farm (FR-U-6)."""
    require_owner(actor)
    membership = _membership(membership_id)
    if membership.person_id == actor.pk:
        raise UserError("Use 'Change my password' for your own password")
    farm_id = require_farm_id()
    if PersonFarm.objects.filter(person=membership.person).exclude(farm_id=farm_id).exists():
        raise UserError("This person uses more than one farm and resets their own password.")
    secret = _check_password(password, membership.farm_username, membership.person.display_name)
    membership.person.set_password(secret)
    membership.person.save(update_fields=["password"])
    end_sessions(membership.person, farm_id)
    audit.record(
        actor, "user.reset_password", "Membership", membership.pk, None, _snapshot(membership)
    )


def transfer_ownership(*, actor: Any, membership_id: Any, password: Any) -> Membership:
    """FR-U-9: the Owner names another active member and confirms with their own password.
    The old Owner becomes Admin in the same transaction."""
    require_owner(actor)
    if not isinstance(password, str) or not actor.check_password(password):
        raise UserError("Your password is wrong")
    target = _membership(membership_id)
    if target.person_id == actor.pk or target.role == Membership.Role.OWNER:
        raise UserError("Choose another person")
    if not target.is_active:
        raise UserError("The new Owner must be an active member")
    current = Membership.objects.select_related("person").get(
        person=actor, role=Membership.Role.OWNER, is_active=True
    )
    before = {"owner": current.farm_username, "new_owner": target.farm_username}
    with transaction.atomic():
        current.role, current.custom_role = Membership.Role.ADMIN, None
        current.save()  # first: only one Owner may exist at any moment
        target.role, target.custom_role = Membership.Role.OWNER, None
        target.save()
    audit.record(
        actor,
        "user.transfer_ownership",
        "Membership",
        target.pk,
        before,
        {"owner": target.farm_username, "admin": current.farm_username},
    )
    return target


def link_partner(*, actor: Any, membership_id: Any, partner_id: Any) -> Membership:
    """Link a login to a partner, or unlink it with ``partner_id=None``. Both are data, not a
    role: a partner's login uses whatever role the Owner gave it (SRS 3)."""
    from apps.partners.models import Partner

    require_owner(actor)
    membership = _membership(membership_id)
    current = Partner.objects.filter(membership=membership).first()
    before = {"partner": current.name if current else None}
    if partner_id in (None, ""):
        if current is not None:
            current.membership = None
            current.save(update_fields=["membership"])
        audit.record(
            actor, "user.partner_link", "Membership", membership.pk, before, {"partner": None}
        )
        return membership
    try:
        partner = Partner.objects.get(pk=partner_id)
    except (Partner.DoesNotExist, ValueError, TypeError) as exc:
        raise UserError("That partner was not found") from exc
    if not membership.is_active:
        raise UserError("Link an active login")
    if partner.membership_id not in (None, membership.pk):
        raise UserError("That partner already has a login")
    if current is not None and current.pk != partner.pk:
        raise UserError("This login is already linked to another partner")
    partner.membership = membership
    partner.save(update_fields=["membership"])
    audit.record(
        actor, "user.partner_link", "Membership", membership.pk, before, {"partner": partner.name}
    )
    return membership


# --- roles --------------------------------------------------------------------------------------


def _codes(raw: Any) -> list[str]:
    if not isinstance(raw, list | tuple):
        raise UserError("Send the codes as a list")
    codes = sorted({str(c) for c in raw})
    refused = [c for c in codes if c in OWNER_ONLY]
    if refused:
        raise UserError(f"Only the Owner can hold: {', '.join(refused)}")
    unknown = [c for c in codes if c not in ASSIGNABLE]
    if unknown:
        raise UserError(f"Unknown permission: {', '.join(unknown)}")
    return codes


def _role_name(raw: Any) -> str:
    name = str(raw or "").strip()
    if not 2 <= len(name) <= 60:
        raise UserError("Give the role a name of 2 to 60 characters")
    return name


def _gate() -> None:
    if not has_feature(Farm.objects.get(pk=require_farm_id()), "custom_roles"):
        raise UserError("Custom roles are not part of this farm's plan")


def create_role(*, actor: Any, name: Any, codes: Any) -> Role:
    require_owner(actor)
    _gate()
    wanted = _codes(codes)
    title = _role_name(name)
    if Role.objects.filter(name__iexact=title).exists():
        raise UserError("A role with that name already exists")
    with transaction.atomic():
        role = Role.objects.create(name=title)
        farm_id = require_farm_id()  # bulk_create skips save(), which would set the farm
        RolePermission.objects.bulk_create(
            RolePermission(farm_id=farm_id, role=role, code=c) for c in wanted
        )
    audit.record(actor, "role.create", "Role", role.pk, None, {"name": title, "codes": wanted})
    return role


def update_role(
    *, actor: Any, role_id: Any, name: Any = None, codes: Any = None, is_active: Any = None
) -> Role:
    require_owner(actor)
    _gate()
    try:
        role = Role.objects.get(pk=role_id)
    except (Role.DoesNotExist, ValueError, TypeError) as exc:
        raise UserError("That role was not found") from exc
    before = {"name": role.name, "codes": sorted(role.codes()), "is_active": role.is_active}
    with transaction.atomic():
        if name is not None:
            title = _role_name(name)
            if Role.objects.filter(name__iexact=title).exclude(pk=role.pk).exists():
                raise UserError("A role with that name already exists")
            role.name = title
        if is_active is not None:
            if (
                not is_active
                and Membership.objects.filter(custom_role=role, is_active=True).exists()
            ):
                raise UserError("People still hold this role; move them to another role first")
            role.is_active = bool(is_active)
        role.save()
        if codes is not None:
            wanted = _codes(codes)
            role.permissions.exclude(code__in=wanted).delete()
            have = set(role.permissions.values_list("code", flat=True))
            farm_id = require_farm_id()
            RolePermission.objects.bulk_create(
                RolePermission(farm_id=farm_id, role=role, code=c) for c in wanted if c not in have
            )
    after = {"name": role.name, "codes": sorted(role.codes()), "is_active": role.is_active}
    audit.record(actor, "role.update", "Role", role.pk, before, after)
    return role


# --- invitations (FR-U-7) -----------------------------------------------------------------------


def _normalise(code: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(code or "").upper())


def _hash(code: Any) -> str:
    return hashlib.sha256(_normalise(code).encode()).hexdigest()


def _new_code() -> str:
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(16))
    return "-".join(raw[i : i + 4] for i in range(0, 16, 4))


def create_invitation(
    *, actor: Any, role: Any, custom_role_id: Any = None
) -> tuple[Invitation, str]:
    """The Owner gets a code to read out. It is shown once; only its hash is kept."""
    require_owner(actor)
    require_seat()
    kind, custom = _role_for(role, custom_role_id)
    code = _new_code()
    invitation = Invitation.objects.create(
        role=kind,
        custom_role=custom,
        code_hash=_hash(code),
        created_by=actor,
        expires_at=timezone.now() + datetime.timedelta(days=INVITATION_DAYS),
    )
    audit.record(
        actor,
        "invitation.create",
        "Invitation",
        invitation.pk,
        None,
        {"role": kind, "custom_role": custom.name if custom else None},
    )
    return invitation, code


def revoke_invitation(*, actor: Any, invitation_id: Any) -> Invitation:
    require_owner(actor)
    try:
        invitation = Invitation.objects.get(pk=invitation_id)
    except (Invitation.DoesNotExist, ValueError, TypeError) as exc:
        raise UserError("That invitation was not found") from exc
    if invitation.used_at is not None or invitation.revoked_at is not None:
        raise UserError("That invitation is already used or revoked")
    invitation.revoked_at = timezone.now()
    invitation.save(update_fields=["revoked_at"])
    audit.record(actor, "invitation.revoke", "Invitation", invitation.pk)
    return invitation


def _open_invitation(code: Any) -> Invitation:
    """The invitation for this code in the CURRENT farm, locked. Wrong, used, revoked and
    expired codes all give the same answer."""
    normalised = _normalise(code)
    invitation = (
        Invitation.objects.select_for_update().filter(code_hash=_hash(normalised)).first()
        if normalised
        else None
    )
    if (
        invitation is None
        or invitation.used_at is not None
        or invitation.revoked_at is not None
        or invitation.expires_at <= timezone.now()
        or (invitation.custom_role is not None and not invitation.custom_role.is_active)
    ):
        raise UserError(INVALID_INVITATION)
    return invitation


def _consume(invitation: Invitation, person: Person, username: str) -> Membership:
    reason = read_only_reason()  # a read-only farm takes nobody new (SRS 18.2)
    if reason is not None:
        raise UserError(reason)
    require_seat(exclude_invitation=invitation.pk)  # its own waiting seat becomes the member
    membership = Membership.objects.create(
        person=person,
        role=invitation.role,
        custom_role=invitation.custom_role,
        farm_username=username,
    )
    invitation.used_by, invitation.used_at = person, timezone.now()
    invitation.save(update_fields=["used_by", "used_at"])
    audit.record(
        person,
        "invitation.use",
        "Invitation",
        invitation.pk,
        None,
        {"farm_username": username, "role": invitation.role},
    )
    return membership


def _free_username(raw: Any) -> str:
    username = str(raw or "").strip().lower()
    if not _USERNAME.match(username):
        raise UserError(
            "Username: 3 to 50 letters, numbers, dots, dashes or underscores, starting with a "
            "letter or number"
        )
    if Membership.objects.filter(farm_username=username).exists():
        raise UserError("That username is already used in this farm")
    return username


def join_with_invitation(
    *, code: Any, farm_username: Any, password: Any, display_name: Any = ""
) -> Membership:
    """A NEW person joins the current farm with a code (the farm's own join page)."""
    with transaction.atomic():
        invitation = _open_invitation(code)
        username = _free_username(farm_username)
        name = str(display_name or "").strip()[:150]
        secret = _check_password(password, username, name)
        person = Person.objects.create_person(password=secret, display_name=name)
        return _consume(invitation, person, username)


def accept_invitation(*, person: Any, address: Any, code: Any, farm_username: Any) -> Membership:
    """A person who already has a login in another farm joins a second farm: the farm is found
    from its address, and the code is checked under THAT farm's own context. Nobody can attach a
    person by typing a name; only a code the Owner handed over works."""
    host = str(address or "").strip().lower().split("://")[-1].split("/")[0].split(":")[0]
    domain = FarmDomain.objects.select_related("farm").filter(host=host).first() if host else None
    if domain is None or domain.farm_id == require_farm_id():
        raise UserError(INVALID_INVITATION)
    with transaction.atomic(), activated(domain.farm_id):
        invitation = _open_invitation(code)
        if Membership.objects.filter(person=person).exists():
            raise UserError("You already have a login in that farm")
        username = _free_username(farm_username)
        return _consume(invitation, person, username)


def change_own_password(*, person: Any, current: Any, new: Any) -> None:
    """Self-service password change. The password is the person's for every farm, so their
    other sessions end by themselves (Django ties a session to the password hash)."""
    if not isinstance(current, str) or not person.check_password(current):
        raise UserError("Your current password is wrong")
    membership = Membership.objects.filter(person=person, is_active=True).first()
    secret = _check_password(
        new, membership.farm_username if membership else "", person.display_name
    )
    if secret == current:
        raise UserError("Choose a different password")
    person.set_password(secret)
    person.must_change_password = False
    person.save(update_fields=["password", "must_change_password"])
    audit.record(person, "user.change_password", "Membership", membership.pk if membership else "")
