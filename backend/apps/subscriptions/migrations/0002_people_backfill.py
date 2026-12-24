from django.db import migrations
from django.db.models import Count


def backfill(apps, schema_editor):  # type: ignore[no-untyped-def]
    """FarmUsage.people = active memberships per farm (kept up to date by Membership.save)."""
    Membership = apps.get_model("accounts", "Membership")
    FarmUsage = apps.get_model("subscriptions", "FarmUsage")
    counts = (
        Membership.objects.filter(is_active=True).values("farm_id").annotate(n=Count("id"))
    )
    for row in counts:
        FarmUsage.objects.update_or_create(farm_id=row["farm_id"], defaults={"people": row["n"]})


class Migration(migrations.Migration):
    dependencies = [
        ("subscriptions", "0001_subscriptions"),
        ("accounts", "0007_supportaccessgrant"),
    ]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
