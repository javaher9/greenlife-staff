from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('core', '0144_instagram_room_snapshot')]
    operations = [
        migrations.AddField(
            model_name='visitappointment',
            name='reception_arrived_at',
            field=models.DateTimeField(null=True, blank=True),
        ),
    ]
