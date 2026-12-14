"""Actual out-of-cycle proposals: separate from visit log until a real booking."""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies=[
        ('core','0157_native_farsicom_device_bookings'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations=[
        migrations.CreateModel(
            name='IndependentTreatmentRequest',
            fields=[
                ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
                ('status',models.CharField(choices=[('draft','پیش‌نویس مشاور'),('pending_review','منتظر بررسی پزشک'),('approved','تأیید پزشکی'),('rejected','برگشت به مشاور'),('scheduled','نوبت واقعی ثبت شده')],default='draft',db_index=True,max_length=20)),
                ('consultant_note',models.TextField(blank=True,max_length=2000)),
                ('medical_note',models.TextField(blank=True,max_length=2500)),
                ('medical_reviewed_at',models.DateTimeField(blank=True,null=True)),
                ('created_at',models.DateTimeField(default=django.utils.timezone.now)),
                ('updated_at',models.DateTimeField(auto_now=True)),
                ('actual_appointment',models.OneToOneField(blank=True,null=True,on_delete=django.db.models.deletion.PROTECT,related_name='independent_treatment_request',to='core.visitappointment')),
                ('branch',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='independent_treatment_requests',to='core.branch')),
                ('consultant',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='independent_treatment_requests',to=settings.AUTH_USER_MODEL)),
                ('medical_reviewed_by',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL,related_name='reviewed_independent_treatments',to=settings.AUTH_USER_MODEL)),
                ('patient',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='independent_treatment_requests',to='core.patientprofile')),
            ],
            options={'ordering':['-created_at','-id']},
        ),
        migrations.CreateModel(
            name='IndependentTreatmentItem',
            fields=[
                ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
                ('kind',models.CharField(choices=[('device','دستگاه'),('lipolytic','لیپولیتیک')],max_length=15)),
                ('title',models.CharField(max_length=180)),
                ('area',models.CharField(blank=True,max_length=140)),
                ('quantity',models.PositiveSmallIntegerField(default=1)),
                ('units_per_session',models.PositiveSmallIntegerField(default=1)),
                ('unit_price_toman',models.DecimalField(decimal_places=0,max_digits=18)),
                ('note',models.TextField(blank=True,max_length=2000)),
                ('created_at',models.DateTimeField(default=django.utils.timezone.now)),
                ('request',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='items',to='core.independenttreatmentrequest')),
            ],
            options={'ordering':['id']},
        ),
        migrations.AddIndex(
            model_name='independenttreatmentrequest',
            index=models.Index(fields=['branch','status','-created_at'],name='indtr_branch_status_date'),
        ),
        migrations.AlterField(
            model_name='visitappointment',
            name='source',
            field=models.CharField(choices=[('call_center','کال‌سنتر'),('receptionist','منشی'),('independent','نوبت واقعی خدمات خارج از چرخه'),('admin','مدیریت')],default='call_center',max_length=20),
        ),
    ]
