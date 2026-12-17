import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('core', '0163_executive_digest')]

    operations = [
        migrations.CreateModel(
            name='AgentIntake',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('agent', models.CharField(db_index=True, max_length=32)),
                ('fresh', models.BooleanField()),
                ('lead', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE,
                                              related_name='agent_intake', to='core.referrallead')),
            ],
        ),
    ]
