"""Single-source global device pricing and treatment-catalog editing regression."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse

from core.consultant_sales_views import _catalog_price
from core.device_pricing import (
    device_unit_price, from_toman_to_million, to_toman_from_million,
)
from core.doctor_views import _catalog_options
from core.models import (
    Branch, DeviceBaseTariff, DeviceTypeSchedule, PhysicalDevice, TreatmentCatalogItem,
)


class UnifiedDevicePricingTests(TestCase):
    def setUp(self):
        self.branch=Branch.objects.create(name="نیاوران آزمایشی قیمت")
        self.other_branch=Branch.objects.create(name="پونک آزمایشی قیمت")
        self.superuser=User.objects.create_superuser(
            username="catalog-unit-admin",email="unit-admin@example.com",
            password="StrongPass123",
        )
        self.role_admin=User.objects.create_user(
            username="catalog-role-admin",password="StrongPass123",
        )
        self.role_admin.profile.role="admin"
        self.role_admin.profile.branch=self.branch
        self.role_admin.profile.save(update_fields=["role","branch"])
        self.manager=User.objects.create_user(username="catalog-unit-manager",password="StrongPass123")
        self.manager.profile.role="manager"
        self.manager.profile.branch=self.branch
        self.manager.profile.save(update_fields=["role","branch"])
        self.em=DeviceTypeSchedule.objects.create(
            code="UTPRICEEM30",name="EM تست قیمت",treatment_minutes=30,preparation_minutes=10,
        )
        self.cryo=DeviceTypeSchedule.objects.create(
            code="UTPRICECRYO60",name="کرایو تست قیمت",treatment_minutes=60,preparation_minutes=20,
            price_unit="cup",
        )
        self.physical=PhysicalDevice.objects.create(
            branch=self.branch,device_type=self.em,name="EM-1",
        )

    def test_money_value_is_million_toman_and_is_lossless(self):
        self.assertEqual(to_toman_from_million("5"),Decimal("5000000"))
        self.assertEqual(to_toman_from_million("2.5"),Decimal("2500000"))
        self.assertEqual(from_toman_to_million(10000000),"10")
        self.assertIsNone(to_toman_from_million(""))
        with self.assertRaises(ValueError):
            to_toman_from_million("-1")
        with self.assertRaises(ValueError):
            to_toman_from_million("1.0001")

    def test_base_drives_bank_and_new_quotes_for_both_branches(self):
        TreatmentCatalogItem.objects.create(
            category="device", name=self.em.name, price_toman=Decimal("4200000"), branch=self.branch,
        )
        self.em.unit_price_toman=Decimal("5500000000000")
        self.em.save(update_fields=["unit_price_toman"])
        define, _=DeviceTypeSchedule.objects.update_or_create(
            code="DIF70", defaults={"name":"Canonical DEFINE test", "price_unit":"session", "unit_price_toman":10_000_000},
        )
        self.client.force_login(self.superuser)
        for base, doubled in ((6,12),(7,14)):
            result=self.client.post(reverse("treatment_catalog_settings"),{
                "action":"base_device_tariff","base_price_toman":str(base),
            },follow=True)
            self.assertContains(result, f"<bdi dir=\"ltr\">{base}</bdi> میلیون تومان")
            self.assertContains(result, f"<bdi dir=\"ltr\">{doubled}</bdi> میلیون تومان / هر کاپ")
            self.assertNotContains(result, "5500000")
            self.assertEqual(device_unit_price(self.em.name,self.branch),base*1_000_000)
            self.assertEqual(device_unit_price(self.em.name,self.other_branch),base*1_000_000)
            self.assertEqual(_catalog_price(self.branch,"device",self.em.name),base*1_000_000)
            self.assertEqual(_catalog_price(self.branch,"device","Double Define"),doubled*1_000_000)
            self.assertEqual(_catalog_price(self.branch,"device",define.name),doubled*1_000_000)
            rows={row["name"]:row["price"] for row in _catalog_options("device",self.branch,())}
            self.assertEqual(rows[self.em.name],f"{base} میلیون تومان / هر جلسه")
            self.assertEqual(rows[define.name],f"{doubled} میلیون تومان / هر کاپ")
        self.em.refresh_from_db()
        define.refresh_from_db()
        self.assertEqual(self.em.unit_price_toman,Decimal("5500000000000"))
        self.assertEqual(define.unit_price_toman,10_000_000)
        self.assertEqual(define.price_unit,"session")

    def test_bank_not_legacy_catalog_drives_doctor_and_services_listing(self):
        TreatmentCatalogItem.objects.create(
            category="device",name="نام قدیمی خارج از بانک",price_toman=Decimal("1000000")
        )
        self.client.force_login(self.superuser)
        response=self.client.get(reverse("treatment_catalog_settings")+"?category=device")
        self.assertEqual(response.status_code,200)
        self.assertContains(response,"EM تست قیمت")
        self.assertContains(response,"کرایو تست قیمت")
        self.assertNotContains(response,"نام قدیمی خارج از بانک")
        choices=[row["name"] for row in _catalog_options("device",self.branch,())]
        self.assertIn(self.em.name,choices)
        self.assertIn(self.cryo.name,choices)
        self.assertNotIn("نام قدیمی خارج از بانک",choices)
        self.em.is_active=False
        self.em.save(update_fields=["is_active"])
        self.assertNotIn(self.em.name,[x["name"] for x in _catalog_options("device",self.branch,())])

    def test_bank_can_edit_units_but_not_override_base(self):
        self.client.force_login(self.role_admin)
        DeviceBaseTariff.objects.update_or_create(pk=1, defaults={"price_toman": 6_000_000})
        url=reverse("device_capacity_settings")
        payload={"branch":str(self.branch.pk),"type_id":str(self.cryo.pk),
                 "unit_price_million":"3.5","price_unit":"session"}
        response=self.client.post(url,dict(payload,action="device_price"),follow=True)
        self.assertContains(response,"قیمت‌ها از تعرفه پایه")
        self.cryo.refresh_from_db()
        self.assertIsNone(self.cryo.unit_price_toman)
        self.assertEqual(self.cryo.price_unit,"cup")
        response=self.client.post(url,dict(payload,action="device_unit"),follow=True)
        self.cryo.refresh_from_db()
        self.assertIsNone(self.cryo.unit_price_toman)
        self.assertEqual(self.cryo.price_unit,"session")
        self.assertEqual(self.cryo.treatment_minutes,60)
        self.assertContains(response,'<bdi dir="ltr">6</bdi> میلیون تومان / هر جلسه')
        self.assertNotContains(response,'name="unit_price_million"')
        define, _ = DeviceTypeSchedule.objects.update_or_create(
            code="DIF70",defaults={"name":"DEFINE","price_unit":"cup"},
        )
        self.client.post(url,dict(payload,type_id=define.pk,action="device_unit"))
        define.refresh_from_db()
        self.assertEqual(define.price_unit,"cup")

    def test_manager_cannot_change_any_device_price(self):
        self.client.force_login(self.manager)
        response=self.client.post(reverse("device_capacity_settings"),{
            "branch":str(self.branch.pk),"action":"device_price",
            "type_id":str(self.em.pk),"unit_price_million":"9","price_unit":"cup",
        })
        self.assertEqual(response.status_code,403)
        self.assertEqual(self.client.post(reverse("device_capacity_settings"),{
            "branch":str(self.branch.pk),"action":"device_unit",
            "type_id":str(self.em.pk),"price_unit":"cup",
        }).status_code,403)
        self.em.refresh_from_db()
        self.assertIsNone(self.em.unit_price_toman)
        self.assertEqual(self.em.price_unit,"session")
        self.assertEqual(self.client.get(reverse("treatment_catalog_settings")).status_code,403)

    def test_existing_treatment_can_be_edited_and_persists(self):
        item=TreatmentCatalogItem.objects.create(
            category="diet",name="رژیم قبل",branch=None,notes="قدیمی",
        )
        self.client.force_login(self.role_admin)
        response=self.client.post(reverse("treatment_catalog_settings"),{
            "action":"save","item_id":str(item.pk),
            "category":"diet","name":"رژیم اصلاح شده",
            "price_toman":"2.5","unit_label":"نسخه",
            "notes":"توضیح جدید","sort_order":"15","is_active":"1","branch":"",
        },follow=True)
        self.assertEqual(response.status_code,200)
        item.refresh_from_db()
        self.assertEqual(item.name,"رژیم اصلاح شده")
        self.assertEqual(item.notes,"توضیح جدید")
        self.assertEqual(item.price_toman,Decimal("2500000"))
        self.assertEqual(TreatmentCatalogItem.objects.filter(pk=item.pk).count(),1)
        self.assertContains(response,"رژیم اصلاح شده")
        self.assertContains(response,"ویرایش اطلاعات")

    def test_doctor_catalog_shows_millions_not_raw_toman(self):
        for category,amount,expected in (
            ("diet","32000000","32"),
            ("recommendation","2500000","2.5"),
            ("print_template","1000000","1"),
            ("lipolytic","4250000","4.25"),
        ):
            item=TreatmentCatalogItem.objects.create(
                category=category,name="مبلغ پزشک "+category,
                price_toman=Decimal(amount),
            )
            row=next(x for x in _catalog_options(category,self.branch,()) if x["name"]==item.name)
            self.assertEqual(row["price"],expected)
            self.assertNotIn("000000",row["price"])
            item.refresh_from_db()
            self.assertEqual(item.price_toman,Decimal(amount))

    def test_base_tariff_input_is_in_million_toman(self):
        self.client.force_login(self.role_admin)
        response=self.client.post(reverse("treatment_catalog_settings"),{
            "action":"base_device_tariff","base_price_toman":"10",
        },follow=True)
        self.assertEqual(response.status_code,200)
        self.assertEqual(DeviceBaseTariff.current(),Decimal("10000000"))
        self.assertContains(response,'value="10"')

    def test_device_capacity_page_displays_accessible_controls_and_device_statuses(self):
        self.client.force_login(self.role_admin)
        url=reverse("device_capacity_settings")+"?branch="+str(self.branch.pk)
        self.physical.is_active=True
        self.physical.save(update_fields=["is_active"])
        response=self.client.get(url)
        self.assertEqual(response.status_code,200)
        self.assertContains(response,"آخرین شروع نوبت")
        self.assertContains(response,"دستگاه فعال")
        self.assertContains(response,'aria-pressed="true"')
        self.assertContains(response,"cap-summary-pill")
        self.assertContains(response,reverse("device_booking_schedule")+"?branch="+str(self.branch.pk))

        self.physical.is_active=False
        self.physical.save(update_fields=["is_active"])
        response=self.client.get(url)
        self.assertContains(response,"دستگاه غیرفعال")
        self.assertContains(response,'aria-pressed="false"')
        self.assertContains(response,"cap-device-row is-off")

    def test_selected_branch_is_visible_in_device_settings_titles(self):
        self.client.force_login(self.role_admin)
        url=reverse("device_capacity_settings")
        for branch in (self.branch,self.other_branch):
            with self.subTest(branch=branch.name):
                response=self.client.get(url+"?branch="+str(branch.pk))
                self.assertEqual(response.status_code,200)
                self.assertContains(response,"تنظیمات دستگاه‌های "+branch.name)
                self.assertContains(response,"دستگاه‌های شعبه "+branch.name)
                self.assertContains(response,'value="'+str(branch.pk)+'" selected')

    def test_device_plaque_separation_styles_are_scoped_to_settings_page(self):
        self.client.force_login(self.role_admin)
        response=self.client.get(reverse("device_capacity_settings")+"?branch="+str(self.branch.pk))
        self.assertContains(response,"v41.2: visually separate each independent device/type plaque")
        self.assertContains(response,".cap-device-head{gap:14px;padding-bottom:14px")
        self.assertContains(response,".cap-row{margin-top:0;margin-bottom:20px")
