"""``manage.py create_operator <login>``: make a platform operator. The password is asked for on
the terminal (never taken from the command line, so it is not left in shell history) and must
pass the same rules as any password."""

from __future__ import annotations

import getpass
from typing import Any

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.accounts.models import Person
from apps.accounts.services import UserError, check_new_password


class Command(BaseCommand):
    help = "Create a platform operator (signs in on the platform address)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("login")

    def handle(self, *args: Any, **o: Any) -> None:
        login = str(o["login"]).strip().lower()
        if not login or Person.objects.filter(login_name=login).exists():
            raise CommandError("That login is empty or already used.")
        first = getpass.getpass("Password: ")
        if first != getpass.getpass("Again: "):
            raise CommandError("The two passwords differ.")
        try:
            check_new_password(first, login)
        except (ValidationError, UserError) as exc:
            raise CommandError(str(exc)) from exc
        Person.objects.create_operator(login, first)
        self.stdout.write(f"Operator {login} created.")
