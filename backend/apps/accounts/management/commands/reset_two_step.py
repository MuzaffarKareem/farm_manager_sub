"""``manage.py reset_two_step``: switch off a person's two-step sign-in after they lost their phone
and their backup codes. The operator must first be sure who is asking (a call, in person). A farm
person is named by farm address and farm username; an operator by login name."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.accounts.models import Membership, Person, TwoStep
from apps.farms.context import farm_context
from apps.farms.models import Farm, FarmDomain
from apps.subscriptions.services import platform_audit


class Command(BaseCommand):
    help = (
        "Turn off two-step sign-in for one person (operator action, written to the platform log)."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--operator", help="login name of an operator")
        parser.add_argument("--host", help="the farm's address")
        parser.add_argument("--username", help="the person's username on that farm")

    def handle(self, *args: Any, **o: Any) -> None:
        farm: Farm | None = None
        if o["operator"]:
            person = Person.objects.filter(login_name=o["operator"], is_platform=True).first()
        elif o["host"] and o["username"]:
            domain = (
                FarmDomain.objects.select_related("farm").filter(host=o["host"].lower()).first()
            )
            if domain is None:
                raise CommandError("No farm has that address.")
            farm = domain.farm
            with farm_context(farm):
                m = (
                    Membership.objects.select_related("person")
                    .filter(farm_username=o["username"].lower())
                    .first()
                )
            person = m.person if m else None
        else:
            raise CommandError("Give --operator, or --host and --username.")
        if person is None:
            raise CommandError("Nobody matches.")
        deleted, _ = TwoStep.objects.filter(person=person).delete()
        platform_audit(None, "two_step.reset", farm, {"person": person.pk}, None)
        self.stdout.write("Two-step sign-in switched off." if deleted else "It was not on.")
