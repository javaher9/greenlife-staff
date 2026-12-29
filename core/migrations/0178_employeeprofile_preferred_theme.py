from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('core', '0177_executive_future_idea')]
    operations = [
        migrations.AddField(
            model_name='employeeprofile', name='preferred_theme',
            field=models.CharField(max_length=12, choices=[('default', 'پیش‌فرض استاف'), ('light', 'روشن')], default='default'),
        ),
    ]
