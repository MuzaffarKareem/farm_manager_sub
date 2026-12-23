from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.core.db_roles import MissingSuperuser, apply_grants_and_verify, setup_roles_and_database
from config.settings.base import env


class Command(BaseCommand):
    help = (
        "Create fl_owner and fl_app and the database, grant rights, and verify that fl_app is "
        "not a superuser, has no BYPASSRLS and owns no table. Safe to re-run after every migrate."
    )

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--grants-only",
            action="store_true",
            help="Only re-apply grants and verify (after migrate).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        db = settings.DATABASES["default"]
        try:
            if options["grants_only"]:
                problems = apply_grants_and_verify(db["NAME"])
            else:
                app_password = env("FL_APP_PASSWORD", default="")
                owner_password = env("DB_PASSWORD", default="")
                if not owner_password or not app_password:
                    raise CommandError("Set DB_PASSWORD and FL_APP_PASSWORD in backend/.env")
                problems = setup_roles_and_database(owner_password, app_password)
        except MissingSuperuser as exc:
            raise CommandError(str(exc)) from exc
        if problems:
            raise CommandError("Role precondition failed: " + "; ".join(problems))
        self.stdout.write(self.style.SUCCESS("Roles OK: fl_app is restricted and owns nothing."))
