"""``manage.py check_template``: hold every farm to the golden template (FR-L1)."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.farms.context import farm_context
from apps.farms.golden import template_problems
from apps.farms.models import Farm


class Command(BaseCommand):
    help = "Every farm must contain the whole starter template (it may hold more, never less)."

    def handle(self, *args: Any, **options: Any) -> None:
        bad = 0
        for farm in Farm.objects.order_by("pk"):
            with farm_context(farm):
                problems = template_problems(exact=False)
            if problems:
                bad += 1
                self.stderr.write(f"Farm {farm.pk} ({farm.name}): " + "; ".join(problems))
        if bad:
            raise CommandError(f"{bad} farm(s) are missing starter data")
        self.stdout.write("Every farm contains the starter template.")
