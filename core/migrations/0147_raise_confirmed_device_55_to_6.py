"""Apply the approved 5.5-to-6 million toman device tariff change only."""
from decimal import Decimal

from django.db import migrations


OLD = Decimal("5500000")
OLD_DOUBLE_SCALED = Decimal("5500000000000")
NEW = Decimal("6000000")


def raise_confirmed_device_tariffs(apps, schema_editor):
    alias = schema_editor.connection.alias
    schedule = apps.get_model("core", "DeviceTypeSchedule").objects.using(alias)
    legacy = apps.get_model("core", "TreatmentCatalogItem").objects.using(alias)
    base = apps.get_model("core", "DeviceBaseTariff").objects.using(alias)
    old = (OLD, OLD_DOUBLE_SCALED)

    # Do not infer any other tariff, change units, or touch previously recorded
    # clinic packages, receipts, or non-device catalog rows.
    scheduled_count = schedule.filter(unit_price_toman__in=old).update(unit_price_toman=NEW)
    legacy_count = legacy.filter(category="device", price_toman__in=old).update(price_toman=NEW)
    base_count = base.filter(pk=1, price_toman__in=old).update(price_toman=NEW)
    print(
        f"Confirmed 5.5M to 6M device tariffs: bank={scheduled_count}, "
        f"legacy_device={legacy_count}, base={base_count}",
        flush=True,
    )


class Migration(migrations.Migration):
    dependencies = [("core", "0146_repair_confirmed_device_tariffs")]
    operations = [
        # A rollback must not guess which already-valid 6M rows to lower.
        migrations.RunPython(raise_confirmed_device_tariffs, migrations.RunPython.noop),
    ]
