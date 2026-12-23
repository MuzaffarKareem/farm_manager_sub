"""FR-L1: expense heads joined the starter template, so every existing farm gets them."""

from django.db import migrations


def apply(apps, schema_editor):
    from apps.farms.starter import apply_template_to_all_farms

    apply_template_to_all_farms()


class Migration(migrations.Migration):
    dependencies = [
        ("expenses", "0001_initial"),
        ("cash", "0002_financialaccount_partner_alter_financialaccount_kind_and_more"),
        ("ledger", "0003_journalline_partner_and_more"),
        ("masters", "0002_unique_farm_keys"),
        ("farms", "0002_farmprofile"),
    ]
    operations = [migrations.RunPython(apply, migrations.RunPython.noop)]
