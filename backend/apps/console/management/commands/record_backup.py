"""``manage.py record_backup --file path``: tell the console a backup was made.

The backup script calls this after ``pg_dump`` succeeds. It stores the time, size and SHA-256 of
the file so the health page can show the last backup and warn when it is old."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.console.models import BackupRun


class Command(BaseCommand):
    help = "Record that a database backup file was made."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--file", required=True, help="the backup file just written")
        parser.add_argument("--note", default="", help="where it was copied to, for example")

    def handle(self, *args: Any, **o: Any) -> None:
        path = Path(o["file"])
        if not path.is_file() or path.stat().st_size == 0:
            raise CommandError(f"{path} is missing or empty; nothing recorded")
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        run = BackupRun.objects.create(
            size_bytes=path.stat().st_size, checksum=digest.hexdigest(), note=o["note"][:200]
        )
        self.stdout.write(f"Backup recorded: {run.size_bytes} bytes, sha256 {run.checksum[:12]}...")
