import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('core', '0161_private_call_center_event')]

    operations = [
        migrations.CreateModel(
            name='AgentScanPulse',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('checked_at', models.DateTimeField()),
            ],
        ),
        migrations.CreateModel(
            name='AgentOpportunity',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('desk', models.CharField(max_length=16)),
                ('detected_at', models.DateTimeField(db_index=True)),
                ('lead', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE,
                                              related_name='agent_opportunity', to='core.referrallead')),
            ],
        ),
    ]
