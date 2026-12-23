from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from apps.core.db_constraints import links_without_composite_fk, tables_missing_rls


class Command(BaseCommand):
    help = "Fail if any table with a farm_id column lacks row-level security or its policy."

    def handle(self, *args: Any, **options: Any) -> None:
        with connection.cursor() as cursor:
            missing = tables_missing_rls(cursor)
            loose = links_without_composite_fk(cursor)
        if missing:
            raise CommandError("Missing RLS or policy: " + ", ".join(missing))
        if loose:
            raise CommandError("Links without a same-farm composite key: " + ", ".join(loose))
        self.stdout.write(
            self.style.SUCCESS(
                "Every farm table has RLS and a policy; every farm link is same-farm."
            )
        )
