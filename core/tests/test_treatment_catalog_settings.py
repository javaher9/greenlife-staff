from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.models import Branch, DeviceBaseTariff, TreatmentCatalogItem, DeviceTypeSchedule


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


    def test_million_fields_submit_once_and_ignore_legacy_device_override(self):
        device=DeviceTypeSchedule.objects.create(code='TEST-30-UNIT',name='دستگاه 30',unit_price_toman=5500000000000)
        TreatmentCatalogItem.objects.create(category='lipolytic',name='تعرفه مزو',price_toman=3500000)
        response=self.client.post(reverse('treatment_catalog_settings'),{
            'action':'base_device_tariff','base_price_toman':'5.5',
        },follow=True)
        self.assertEqual(DeviceBaseTariff.current(),5500000)
        self.assertContains(response,'<bdi dir="ltr">5.5</bdi> میلیون تومان')
        self.assertContains(response,'name="base_price_toman" data-money-exempt="1"')
        self.assertNotContains(response,'name="unit_price_million"')
        self.assertNotContains(response,'· نیازمند بررسی واحد')
        self.assertContains(self.client.get(reverse('treatment_catalog_settings'), {'category':'lipolytic'}),
                            '<bdi dir="ltr">3.5</bdi> میلیون تومان')
        response=self.client.post(reverse('treatment_catalog_settings'),{
            'action':'device_price','type_id':device.pk,'unit_price_million':'8','price_unit':'cup',
        },follow=True)
        self.assertContains(response,'قیمت دستگاه‌ها از تعرفه پایه')
        device.refresh_from_db()
        self.assertEqual(device.unit_price_toman,5500000000000)
        self.assertEqual(device.price_unit,'session')
        self.assertEqual(DeviceBaseTariff.current(),5500000)

    def test_category_tabs_render_only_the_chosen_group(self):
        catalog_url = reverse('treatment_catalog_settings')
        names = {
            'diet': 'Synthetic diet tab row',
            'recommendation': 'Synthetic recommendation tab row',
            'print_template': 'Synthetic print-template tab row',
            'device': 'Synthetic device tab row',
            'lipolytic': 'Synthetic lipolytic tab row',
            'daya_package': 'پکیج دایا',
        }
        for key, name in names.items():
            if key == 'device':
                DeviceTypeSchedule.objects.create(code='CAT-TAB-DEVICE', name=name)
            elif key != 'daya_package':
                TreatmentCatalogItem.objects.create(category=key, name=name, price_toman=3500000)

        for selected in names:
            with self.subTest(selected=selected):
                response = self.client.get(catalog_url, {'category': selected})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['selected_category'], selected)
                self.assertEqual([group['key'] for group in response.context['groups']], [selected])
                self.assertContains(response, f'data-catalog-category="{selected}"', count=1)
                self.assertContains(response, names[selected])
                for other, name in names.items():
                    if other != selected:
                        self.assertNotContains(response, f'data-catalog-category="{other}"')
                        if other != 'daya_package':  # Its tab label remains in navigation.
                            self.assertNotContains(response, name)
                if selected == 'device':
                    self.assertContains(response, 'name="base_price_toman"')
                    self.assertNotContains(response, 'class="catalog-form"')
                else:
                    self.assertNotContains(response, 'name="base_price_toman"')
                if selected not in ('diet', 'recommendation'):
                    self.assertNotContains(response, 'مدیریت محتوای رژیم‌ها و توصیه‌ها')

        for filters in ({}, {'category': 'unknown'}):
            all_items = self.client.get(catalog_url, filters)
            self.assertEqual([group['key'] for group in all_items.context['groups']], list(names))
            for name in names.values():
                self.assertContains(all_items, name)
