from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.models import Branch, TreatmentCatalogItem, DeviceTypeSchedule


class TreatmentCatalogSettingsTests(TestCase):
    def setUp(self):
        self.admin=User.objects.create_superuser(
            username='catalog-admin',
            email='admin@example.com',
            password='StrongPass123',
        )
        self.branch=Branch.objects.create(name='نیاوران کاتالوگ')
        self.client.login(username='catalog-admin',password='StrongPass123')

    def test_admin_can_add_catalog_item_with_price(self):
        response=self.client.post(reverse('treatment_catalog_settings'),{
            'action':'save',
            'category':'lipolytic',
            'name':'لیپولیتیک گرید ۳',
            'price_toman':'3.5',
            'unit_label':'جلسه',
            'branch':str(self.branch.pk),
            'sort_order':'10',
            'is_active':'1',
            'notes':'پروتکل داخلی تست',
        },follow=True)
        self.assertEqual(response.status_code,200)
        item=TreatmentCatalogItem.objects.get(name='لیپولیتیک گرید ۳')
        self.assertEqual(item.category,'lipolytic')
        self.assertEqual(int(item.price_toman),3500000)
        self.assertEqual(item.branch,self.branch)
        self.assertTrue(item.is_active)

    def test_money_inputs_use_global_million_toman_convention(self):
        response=self.client.get(reverse('treatment_catalog_settings'))
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'واحد ورود مبلغ: میلیون تومان')
        self.assertContains(response,'Global money-entry convention')
        self.assertContains(response,'مثال: 5 یعنی ۵ میلیون تومان')

    def test_settings_page_lists_catalog_sections(self):
        TreatmentCatalogItem.objects.create(
            category='device',
            name='Double Define',
            price_toman=2500000,
            unit_label='ناحیه',
            created_by=self.admin,
        )
        DeviceTypeSchedule.objects.create(code='UTPRICEDIF70',name='Double Define')
        response=self.client.get(reverse('treatment_catalog_settings'))
        body=response.content.decode('utf-8')
        self.assertIn('تنظیمات خدمات و درمان‌ها',body)
        self.assertIn('Double Define',body)
        self.assertIn('دستگاه',body)

        self.assertLess(body.index('<h3>توصیه</h3>'),body.index('<h3>قالب نسخه</h3>'))
        self.assertLess(body.index('<h3>قالب نسخه</h3>'),body.index('<h3>دستگاه</h3>'))


    def test_million_fields_submit_once_and_review_suspicious_saved_values(self):
        device=DeviceTypeSchedule.objects.create(code='TEST-30-UNIT',name='دستگاه 30',unit_price_toman=30000000)
        response=self.client.get(reverse('treatment_catalog_settings'))
        self.assertContains(response,'<bdi dir="ltr">30</bdi> میلیون تومان')
        self.assertContains(response,'name="price_toman" data-money-exempt="1"')
        self.assertContains(response,'name="base_price_toman" data-money-exempt="1"')
        self.assertContains(response,"name.endsWith('_million')")
        self.assertNotContains(response,'· نیازمند بررسی واحد')
        response=self.client.post(reverse('treatment_catalog_settings'),{'action':'device_price','type_id':device.pk,'unit_price_million':'5.5','price_unit':'session'},follow=True)
        device.refresh_from_db()
        self.assertEqual(device.unit_price_toman,5500000)
        self.assertContains(response,'<bdi dir="ltr">5.5</bdi> میلیون تومان')
        device.unit_price_toman=5500000000000
        device.save(update_fields=['unit_price_toman'])
        self.assertContains(self.client.get(reverse('treatment_catalog_settings')),'· نیازمند بررسی واحد')
        device.refresh_from_db()
        self.assertEqual(device.unit_price_toman,5500000000000)
