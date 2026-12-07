from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0151_clinic_followup_reminders")]
    operations = [
        migrations.AddField(
            model_name="consultationplanitem", name="complimentary_sessions",
            field=models.PositiveSmallIntegerField(default=0),
        ),
    ]
