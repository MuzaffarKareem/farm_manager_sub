from typing import Any

from django.apps import AppConfig
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.db.models.signals import post_migrate


def check_rls_after_migrate(**kwargs: Any) -> None:
    """FR-T20: a migration that adds a farm table without RLS fails the build."""
    from .db_constraints import links_without_composite_fk, tables_missing_rls

    with connection.cursor() as cursor:
        missing = tables_missing_rls(cursor)
        loose = links_without_composite_fk(cursor)
    if missing:
        raise ImproperlyConfigured(
            f"Farm tables without row-level security or policy: {', '.join(missing)}"
        )
    if loose:
        raise ImproperlyConfigured(
            f"Farm links without a same-farm composite key (FR-T6): {', '.join(loose)}"
        )


class CoreConfig(AppConfig):
    name = "apps.core"
    label = "core"

    def ready(self) -> None:
        post_migrate.connect(
            check_rls_after_migrate, sender=self, dispatch_uid="core.check_rls_after_migrate"
        )
