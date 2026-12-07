"""Store provenance for new quotes; do not modify prices or old rows."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0147_raise_confirmed_device_55_to_6")]

    operations = [
        migrations.AddField(
            model_name="consultationplanitem",
            name="catalog_tariff_toman",
            field=models.DecimalField(max_digits=18, decimal_places=0, blank=True, null=True),
        ),
    ]
