"""Correct two administrator-confirmed legacy tariffs, not any inferred prices."""
from decimal import Decimal

from django.db import migrations


def repair_confirmed_device_tariffs(apps, schema_editor):
    device_types = apps.get_model("core", "DeviceTypeSchedule").objects.using(
        schema_editor.connection.alias
    )
    confirmed = (
        ("Body30", "Body", "session", Decimal("5500000000000"), Decimal("5500000")),
        ("DIF70", "DEFINE", "cup", Decimal("10000000000000"), Decimal("10000000")),
    )
    for code, name, unit, incorrect, correct in confirmed:
        record = device_types.filter(code=code, name=name, price_unit=unit)
        changed = record.filter(unit_price_toman=incorrect).update(unit_price_toman=correct)
        if changed:
            status = "corrected"
        elif record.filter(unit_price_toman=correct).exists():
            status = "already correct"
        else:
            status = "unchanged; expected original tariff not found"
        print(f"Confirmed tariff {code}: {status}", flush=True)


class Migration(migrations.Migration):
    dependencies = [("core", "0145_visitappointment_reception_arrived_at")]
    operations = [
        # Never reintroduce a known invalid tariff on application rollback.
        migrations.RunPython(repair_confirmed_device_tariffs, migrations.RunPython.noop),
    ]
