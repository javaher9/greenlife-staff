from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0162_agent_scan'),
    ]

    operations = [
        migrations.CreateModel(
            name='ExecutiveDigest',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('day', models.DateField(unique=True)),
                ('captured_at', models.DateTimeField()),
                ('payload', models.JSONField()),
            ],
        ),
    ]
