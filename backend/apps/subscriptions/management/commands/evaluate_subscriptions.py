"""``manage.py evaluate_subscriptions``: write every farm's state forward by the clock and issue
the renewal bills that are due.

Run once a day by the host's scheduler (Windows Task Scheduler or cron; docs/DEPLOYMENT.md). The
write guard never depends on it (it reads dates), so a missed run only delays the stored column
and the audit line."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from apps.subscriptions.cycle import run_billing
from apps.subscriptions.services import evaluate_all


class Command(BaseCommand):
    help = "Move each farm's stored subscription state to match its dates."

    def handle(self, *args: Any, **options: Any) -> None:
        changed = evaluate_all()
        billed = run_billing()
        self.stdout.write(f"Renewal bills issued: {billed}.")
        self.stdout.write(f"Subscription states updated: {changed} farm(s) changed.")
