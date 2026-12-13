from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('payments', '0011_paymentrequestimage')]

    operations = [
        migrations.AddField(
            model_name='paymentrequest',
            name='expense_report_amount_toman',
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='paymentrequest',
            name='expense_duplicate_of',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='expense_report_duplicates', to='payments.paymentrequest'),
        ),
    ]
