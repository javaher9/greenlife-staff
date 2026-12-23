from django.core.validators import MaxLengthValidator
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('core', '0168_phone_assistant_desk')]
    operations = [
        migrations.AlterField(
            model_name='phoneassistantknowledge', name='answer',
            field=models.TextField(blank=True, validators=[MaxLengthValidator(2400)]),
        ),
        migrations.AddField(
            model_name='phoneassistantknowledge', name='captured_key',
            field=models.CharField(blank=True, editable=False, max_length=64, null=True, unique=True),
        ),
        migrations.AddField(
            model_name='phoneassistantknowledge', name='received_count',
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
    ]
