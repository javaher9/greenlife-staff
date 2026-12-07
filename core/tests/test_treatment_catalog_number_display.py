from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.device_pricing import from_toman_to_million
from core.models import DeviceBaseTariff, TreatmentCatalogItem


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

        self.assertContains(response, 'required value="30"')
        self.assertContains(response, '<bdi dir="ltr">30.5</bdi>')
        self.assertContains(response, 'step="0.001" value="30.5"')
        self.assertContains(response, '<bdi dir="ltr">0</bdi>')
        self.assertContains(response, 'step="0.001" value="0"')
        self.assertNotContains(response, '<bdi dir="ltr">30.500</bdi>')
