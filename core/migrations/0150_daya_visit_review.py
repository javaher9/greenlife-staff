from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('core', '0149_daya_package_catalog'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='DayaVisitReview',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('outcome', models.CharField(choices=[
                    ('reviewed', 'بررسی شد'),
                    ('declined', 'مراجع نخواست'),
                    ('not_applicable', 'مناسب نبود'),
                ], max_length=16)),
                ('reviewed_at', models.DateTimeField(auto_now_add=True)),
                ('appointment', models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, related_name='daya_review', to='core.visitappointment',
                )),
                ('reviewed_by', models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name='daya_visit_reviews', to=settings.AUTH_USER_MODEL,
                )),
            ],
        ),
    ]
