#!/usr/bin/env python
import os
import sys

# Commands that change the schema log in as the table owner; everything else as fl_app.
OWNER_COMMANDS = {"migrate", "makemigrations", "sqlmigrate", "setup_db_roles", "showmigrations"}


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    default = "config.settings.owner" if command in OWNER_COMMANDS else "config.settings.base"
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", default)
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
