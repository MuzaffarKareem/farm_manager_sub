"""THE starter template: what every new farm is copied from (SRS 6.1, 19.2, FR-L1).

Each app owns its own idempotent ``apply_starter()``. ``provision_farm()`` (M9) calls this; so does
every data migration that adds starter data later, for every existing farm.
"""

from __future__ import annotations


def apply_starter_template() -> None:
    """Fill the CURRENT farm (inside farm_context) with the starter data. Safe to re-run."""
    from apps.cash import starter as cash
    from apps.expenses import starter as expenses
    from apps.ledger import starter as ledger
    from apps.masters import starter as masters

    from .models import FarmProfile

    ledger.apply_starter_chart()
    masters.apply_starter()
    cash.apply_starter()
    expenses.apply_starter()
    FarmProfile.objects.get_or_create()


def apply_template_to_all_farms() -> int:
    """For data migrations (FR-L1): bring every existing farm up to the current template."""
    from .context import farm_context
    from .models import Farm

    count = 0
    for farm in Farm.objects.all():
        with farm_context(farm):
            apply_starter_template()
        count += 1
    return count
