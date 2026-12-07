"""Record provenance on future quotes only; legacy items remain unchanged."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0152_daya_complimentary_sessions")]

    operations = [
        migrations.AddField(
            model_name="consultationplanitem", name="device_schedule_code",
            field=models.CharField(max_length=24, blank=True, default=""),
        ),
        migrations.AddField(
            model_name="consultationplanitem", name="device_quote_unit",
            field=models.CharField(max_length=12, blank=True, default=""),
        ),
    ]
