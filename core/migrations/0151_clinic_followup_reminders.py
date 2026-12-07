from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0150_daya_visit_review"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ClinicFollowupReminderPreference",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("opted_out", models.BooleanField(default=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("consultant", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="clinic_followup_reminder_preference", to=settings.AUTH_USER_MODEL,
                )),
            ],
        ),
        migrations.CreateModel(
            name="ClinicFollowupReminderEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source_visit_id", models.PositiveBigIntegerField()),
                ("due_on", models.DateField()),
                ("phase", models.CharField(choices=[("due", "امروز"), ("overdue", "عقب‌افتاده")], max_length=8)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("consultant", models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name="clinic_followup_reminder_events", to=settings.AUTH_USER_MODEL,
                )),
                ("notification", models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name="clinic_followup_events", to="core.staffnotification",
                )),
            ],
            options={"constraints": [models.UniqueConstraint(
                fields=("source_visit_id", "due_on", "phase"), name="clinic_followup_visit_due_phase_uniq",
            )]},
        ),
    ]
