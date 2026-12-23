from __future__ import annotations

from typing import Any

from django.contrib.auth.backends import BaseBackend
from django.http import HttpRequest

from .models import Membership, Person

# A real hash, checked when the name does not exist, so timing does not reveal who exists.
_DUMMY = Person()
_DUMMY.set_password("not-a-real-password")


class MembershipBackend(BaseBackend):
    """Sign in with farm username + password, inside the request's farm (FR-U-2)."""

    def authenticate(  # type: ignore[override]
        self,
        request: HttpRequest | None,
        farm_username: str | None = None,
        password: str | None = None,
        **kwargs: Any,
    ) -> Person | None:
        if request is None or getattr(request, "farm", None) is None or not farm_username:
            return None
        membership = (
            Membership.objects.select_related("person")
            .filter(farm_username=farm_username.strip().lower(), is_active=True)
            .first()
        )
        if membership is None or not membership.person.is_active:
            _DUMMY.check_password(password or "")
            return None
        return membership.person if membership.person.check_password(password or "") else None

    def get_user(self, user_id: int) -> Person | None:
        person = Person.objects.filter(pk=user_id).first()
        return person if person is not None and person.is_active else None
