from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('core', '0143_telegram_consultation_context')]
    operations = [
        migrations.CreateModel(
            name='InstagramRoomSnapshot',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('checked_at', models.DateTimeField()),
                ('accounts', models.JSONField(default=dict)),
            ],
        ),
    ]
