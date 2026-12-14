"""Carry existing lead/flower ownership into out-of-cycle treatments."""
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies=[
        ('core','0158_independent_treatment_workflow'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations=[
        migrations.AddField(
            model_name='independenttreatmentrequest',
            name='attributed_lead',
            field=models.ForeignKey(
                blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL,
                related_name='independent_treatment_requests',to='core.referrallead',
            ),
        ),
        migrations.AddField(
            model_name='independenttreatmentrequest',
            name='call_center_owner',
            field=models.ForeignKey(
                blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL,
                related_name='independent_attributed_treatments',to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
