from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies=[('core','0169_voice_pilot_dispatch')]
    operations=[
        migrations.AddField(model_name='phoneassistantprospect',name='lead_category',field=models.CharField(choices=[('unknown','منبع نامشخص — نیاز به بررسی'),('prior_interest','دارای سابقهٔ درخواست'),('new_intro','معرفی به مخاطب جدید')],db_index=True,default='unknown',max_length=16)),
    ]
