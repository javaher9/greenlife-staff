from django.db import migrations, models


def seed_daya_catalog(apps, schema_editor):
    catalog = apps.get_model("core", "TreatmentCatalogItem").objects.using(
        schema_editor.connection.alias
    )
    catalog.get_or_create(
        category="daya_package", name="پکیج دایا", branch__isnull=True,
        defaults={
            "branch": None, "price_toman": 3_000_000, "unit_label": "جلسه",
            "is_active": True, "notes": "تعرفهٔ هر جلسه برای پیشنهادهای جدید",
        },
    )


class Migration(migrations.Migration):
    dependencies = [("core", "0148_consultation_device_tariff_snapshot")]
    operations = [
        migrations.AlterField(
            model_name="treatmentcatalogitem", name="category",
            field=models.CharField(
                choices=[("diet", "رژیم"), ("recommendation", "توصیه"), ("device", "دستگاه"),
                         ("lipolytic", "لیپولیتیک"), ("daya_package", "پکیج دایا"),
                         ("print_template", "قالب نسخه")],
                db_index=True, max_length=30,
            ),
        ),
        migrations.AlterField(
            model_name="consultationplanitem", name="kind",
            field=models.CharField(
                choices=[("diet", "رژیم"), ("device", "دستگاه"), ("lipolytic", "لیپولیتیک"),
                         ("daya_package", "پکیج دایا"), ("other", "سایر")],
                default="other", max_length=20,
            ),
        ),
        migrations.RunPython(seed_daya_catalog, migrations.RunPython.noop),
    ]
