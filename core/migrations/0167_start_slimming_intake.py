from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('core', '0166_telephone_inventory')]
    operations = [
        migrations.CreateModel(
            name='StartSlimmingIntake',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('external_id', models.CharField(max_length=80, unique=True)),
                ('branch', models.CharField(choices=[('niavaran', 'نیاوران'), ('pounak', 'پونک')], db_index=True, max_length=20)),
                ('contact_consent', models.BooleanField()),
                ('received_at', models.DateTimeField(auto_now_add=True)),
                ('attribution', models.JSONField(default=dict)),
                ('lead', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='start_slimming_intake', to='core.referrallead')),
            ],
        ),
    ]
