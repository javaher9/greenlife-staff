from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.device_pricing import from_toman_to_million
from core.models import DeviceBaseTariff, DeviceTypeSchedule, TreatmentCatalogItem


class TreatmentCatalogNumberDisplayTests(TestCase):
    def test_trims_fractional_padding_without_rounding_or_removing_zero(self):
        cases = (
            (None, ""),
            (0, "0"),
            (30_000_000, "30"),
            (30_500_000, "30.5"),
            (30_050_000, "30.05"),
            (30_000_001, "30.000001"),
            (300_000_000, "300"),
        )
        for amount, expected in cases:
            with self.subTest(amount=amount):
                self.assertEqual(from_toman_to_million(amount), expected)

    def test_catalog_renders_unpadded_prices_in_list_and_initial_values(self):
        owner = get_user_model().objects.create_superuser(
            username="catalog-test-owner", password=None,
        )
        self.client.force_login(owner)
        DeviceBaseTariff.objects.update_or_create(pk=1, defaults={"price_toman": 30_000_000})
        for title, price in (("Fractional", 30_500_000), ("Zero", 0)):
            TreatmentCatalogItem.objects.create(
                category="lipolytic", name=title, price_toman=price,
            )

        response = self.client.get(reverse("treatment_catalog_settings"), {"category": "lipolytic"})

        device_response = self.client.get(reverse("treatment_catalog_settings"), {"category": "device"})
        self.assertContains(device_response, 'required value="30"')
        self.assertContains(response, '<bdi dir="ltr">30.5</bdi>')
        self.assertContains(response, 'step="0.001" value="30.5"')
        self.assertContains(response, '<bdi dir="ltr">0</bdi>')
        self.assertContains(response, 'step="0.001" value="0"')
        self.assertNotContains(response, '<bdi dir="ltr">30.500</bdi>')

    def test_confirmed_tariff_repair_targets_only_matching_bad_records(self):
        method = import_module(
            "core.migrations.0146_repair_confirmed_device_tariffs"
        ).repair_confirmed_device_tariffs
        body, _ = DeviceTypeSchedule.objects.update_or_create(
            code="Body30", defaults={"name": "Body", "price_unit": "session", "unit_price_toman": 5_500_000_000_000},
        )
        define, _ = DeviceTypeSchedule.objects.update_or_create(
            code="DIF70", defaults={"name": "DEFINE", "price_unit": "cup", "unit_price_toman": 10_000_000_000_000},
        )
        other = DeviceTypeSchedule.objects.create(
            code="repair-test-unrelated", name="Other", price_unit="session", unit_price_toman=5_500_000_000_000,
        )
        schema = SimpleNamespace(connection=connection)
        method(apps, schema)
        body.refresh_from_db()
        define.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(body.unit_price_toman, 5_500_000)
        self.assertEqual(define.unit_price_toman, 10_000_000)
        self.assertEqual(other.unit_price_toman, 5_500_000_000_000)
        DeviceTypeSchedule.objects.filter(pk=body.pk).update(unit_price_toman=6_000_000)
        method(apps, schema)
        body.refresh_from_db()
        self.assertEqual(body.unit_price_toman, 6_000_000)

    def test_approved_device_increase_changes_only_confirmed_old_amounts(self):
        method = import_module(
            "core.migrations.0147_raise_confirmed_device_55_to_6"
        ).raise_confirmed_device_tariffs
        targets = [
            DeviceTypeSchedule.objects.create(
                code="raise-test-current", name="Current 5.5", price_unit="session",
                unit_price_toman=5_500_000,
            ),
            DeviceTypeSchedule.objects.create(
                code="raise-test-double-scaled", name="Legacy 5.5", price_unit="session",
                unit_price_toman=5_500_000_000_000,
            ),
        ]
        unaffected = [
            DeviceTypeSchedule.objects.create(
                code="raise-test-define", name="Other device", price_unit="cup",
                unit_price_toman=10_000_000,
            ),
            DeviceTypeSchedule.objects.create(
                code="raise-test-unset", name="Inherits base", price_unit="session",
                unit_price_toman=None,
            ),
        ]
        legacy = TreatmentCatalogItem.objects.create(
            category="device", name="Legacy device", price_toman=5_500_000
        )
        lipolytic = TreatmentCatalogItem.objects.create(
            category="lipolytic", name="Unrelated service", price_toman=5_500_000
        )
        base, _ = DeviceBaseTariff.objects.update_or_create(
            pk=1, defaults={"price_toman": 5_500_000}
        )
        schema = SimpleNamespace(connection=connection)
        method(apps, schema)
        method(apps, schema)
        for row in targets + unaffected:
            row.refresh_from_db()
        for row in (legacy, lipolytic, base):
            row.refresh_from_db()
        self.assertEqual([row.unit_price_toman for row in targets], [6_000_000, 6_000_000])
        self.assertEqual([row.price_unit for row in targets], ["session", "session"])
        self.assertEqual([row.unit_price_toman for row in unaffected], [10_000_000, None])
        self.assertEqual(legacy.price_toman, 6_000_000)
        self.assertEqual(base.price_toman, 6_000_000)
        self.assertEqual(lipolytic.price_toman, 5_500_000)
