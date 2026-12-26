from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('core', '0172_creative_idea_meeting'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(
            name='FlowerAttributionDecision',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('phone', models.CharField(max_length=30)),
                ('evidence', models.CharField(max_length=500)),
                ('status', models.CharField(choices=[('pending','در انتظار تأیید'),('approved','تأیید مدیریت'),('rejected','رد شده')], db_index=True, default='pending', max_length=12)),
                ('receipt_snapshot', models.CharField(max_length=64)),
                ('reviewed_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('receipt', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='flower_attribution_decision', to='core.financialtransaction')),
                ('flower', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='flower_attribution_credits', to=settings.AUTH_USER_MODEL)),
                ('proposed_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='flower_attribution_proposals', to=settings.AUTH_USER_MODEL)),
                ('reviewed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='flower_attribution_reviews', to=settings.AUTH_USER_MODEL)),
            ],
        ),
    ]
