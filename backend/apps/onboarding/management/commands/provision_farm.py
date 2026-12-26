"""Create a farm: ``manage.py provision_farm --name "Green Valley" --address greenvalley
--owner farmer1``. The first password is generated and shown ONCE unless you pass one."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.onboarding.provisioning import ProvisionError, provision_farm


class Command(BaseCommand):
    help = "Create a farm with its address, trial, Owner and starter data, all or nothing."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--name", required=True)
        parser.add_argument(
            "--address", required=True, help="the subdomain label, e.g. greenvalley"
        )
        parser.add_argument("--owner", required=True, help="the Owner's farm username")
        parser.add_argument("--owner-name", default="", help="the Owner's display name")
        parser.add_argument("--time-zone", default="UTC")
        parser.add_argument("--currency-label", default="")
        parser.add_argument("--phone", default="")
        parser.add_argument("--street", default="")
        parser.add_argument(
            "--password", default=None, help="leave out to generate one (shown once)"
        )

    def handle(self, *args: Any, **o: Any) -> None:
        try:
            made = provision_farm(
                name=o["name"],
                address=o["address"],
                owner_username=o["owner"],
                owner_password=o["password"],
                owner_display_name=o["owner_name"],
                time_zone=o["time_zone"],
                currency_label=o["currency_label"],
                phone=o["phone"],
                street=o["street"],
            )
        except ProvisionError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"Farm created: {made.farm.name} at {made.host}")
        self.stdout.write(f"Owner username: {made.owner_username}")
        if made.password:
            self.stdout.write(
                f"First password (shown once, the Owner must change it): {made.password}"
            )
        else:
            self.stdout.write("The first password is the one you gave; the Owner must change it.")
