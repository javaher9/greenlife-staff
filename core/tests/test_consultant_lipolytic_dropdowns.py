"""The consultant lipolytic picker must use the exact doctor's catalog."""
from datetime import time
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.doctor_views import _catalog_options, BODY_AREAS
from core.models import (
    Branch, ConsultationPlan, ConsultationPlanItem, EmployeeProfile,
    TreatmentCatalogItem, VisitAppointment,
)


class ConsultantLipolyticDropdownTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name='تست مشاور لیپولیتیک')
        self.other_branch = Branch.objects.create(name='شعبه دیگر تست لیپولیتیک')
        self.user = User.objects.create_user('consultant-lipo-choice', password='test')
        EmployeeProfile.objects.update_or_create(
            user=self.user, defaults={
                'branch': self.branch, 'role': 'consultant', 'is_active': True,
            }
        )
        self.lipo_original = TreatmentCatalogItem.objects.create(
            category='lipolytic', branch=None,
            name='لیپولیتیک انتخاب اول', is_active=True,
            price_toman=Decimal('3000000'),
        )
        self.lipo_local = TreatmentCatalogItem.objects.create(
            category='lipolytic', branch=self.branch,
            name='لیپولیتیک انتخاب دوم', is_active=True,
            price_toman=Decimal('4000000'),
        )
        self.lipo_other = TreatmentCatalogItem.objects.create(
            category='lipolytic', branch=self.other_branch,
            name='لیپولیتیک مخصوص شعبه دیگر', is_active=True,
        )
        self.lipo_inactive = TreatmentCatalogItem.objects.create(
            category='lipolytic', branch=None,
            name='لیپولیتیک غیرفعال', is_active=False,
        )
        self.visit = VisitAppointment.objects.create(
            branch=self.branch, full_name='بیمار تست لیپولیتیک',
            phone='09120002315', appointment_date=timezone.localdate(),
            appointment_time=time(10, 15), status='arrived', care_stage='consultant',
        )
        self.plan = ConsultationPlan.objects.create(
            appointment=self.visit, consultant=self.user, status='draft',
        )
        self.row = ConsultationPlanItem.objects.create(
            plan=self.plan, kind='lipolytic', source='doctor',
            title=self.lipo_original.name, area='شکم و پهلو',
            quantity=2, unit_price_toman=Decimal('3000000'),
            doctor_snapshot={
                'title': self.lipo_original.name,
                'area': 'شکم و پهلو', 'quantity': 2,
            },
        )
        self.url = reverse('consultant_sales_outcomes')
        self.client.force_login(self.user)

    def test_existing_lipolytic_uses_all_active_doctor_options_and_areas(self):
        response = self.client.get(self.url, {'appointment': self.visit.pk})
        self.assertEqual(response.status_code, 200)
        names = [entry['name'] for entry in response.context['lipolytic_options']]
        physician = [
            entry['name'] for entry in _catalog_options(
                'lipolytic', self.branch, ('لیپولیتیک',)
            )
        ]
        self.assertEqual(names, physician)
        self.assertIn(self.lipo_original.name, names)
        self.assertIn(self.lipo_local.name, names)
        self.assertNotIn(self.lipo_other.name, names)
        self.assertNotIn(self.lipo_inactive.name, names)
        self.assertEqual(response.context['body_areas'], BODY_AREAS)
        self.assertContains(response, 'aria-label="انتخاب لیپولیتیک از فهرست پزشک"')
        self.assertContains(response, 'value="لیپولیتیک انتخاب دوم"')
        self.assertContains(response, 'value="شکم و پهلو"')

    def test_lipolytic_choice_updates_quote_but_preserves_original_prescription(self):
        response = self.client.post(self.url, {
            'action': 'update_item', 'appointment_id': self.visit.pk,
            'item_id': self.row.pk, 'title': self.lipo_local.name,
            'area': 'ران', 'quantity': '2', 'units_per_session': '1',
            'unit_price_million': '4', 'included': '1',
        })
        self.assertEqual(response.status_code, 302)
        self.row.refresh_from_db()
        self.assertEqual(self.row.title, self.lipo_local.name)
        self.assertEqual(self.row.area, 'ران')
        self.assertEqual(self.row.unit_price_toman, Decimal('4000000'))
        self.assertEqual(self.row.doctor_snapshot['title'], self.lipo_original.name)
        self.assertEqual(self.row.doctor_snapshot['area'], 'شکم و پهلو')

    def test_disallow_manual_or_inactive_lipolytic_and_invalid_area(self):
        for name, area in (
            ('لیپولیتیک تایپی و غیرمجاز', 'شکم و پهلو'),
            (self.lipo_other.name, 'شکم و پهلو'),
            (self.lipo_inactive.name, 'شکم و پهلو'),
            (self.lipo_original.name, 'ناحیه غیرمجاز'),
        ):
            response = self.client.post(self.url, {
                'action': 'update_item', 'appointment_id': self.visit.pk,
                'item_id': self.row.pk, 'title': name, 'area': area,
                'quantity': '2', 'unit_price_million': '3', 'included': '1',
            })
            self.assertEqual(response.status_code, 302)
            self.row.refresh_from_db()
            self.assertEqual(self.row.title, self.lipo_original.name)
            self.assertEqual(self.row.area, 'شکم و پهلو')

    def test_legacy_label_remains_selected_and_editable_without_overwriting(self):
        self.row.title = 'نام قدیمی لیپولیتیک'
        self.row.area = 'ناحیه ثبت‌شده قدیمی'
        self.row.save(update_fields=['title', 'area'])
        response = self.client.get(self.url, {'appointment': self.visit.pk})
        self.assertContains(response, 'ثبت‌شده قبلی: نام قدیمی لیپولیتیک')
        self.assertContains(response, 'ثبت‌شده قبلی: ناحیه ثبت‌شده قدیمی')
        saved = self.client.post(self.url, {
            'action': 'update_item', 'appointment_id': self.visit.pk,
            'item_id': self.row.pk, 'title': self.row.title,
            'area': self.row.area, 'quantity': '3', 'units_per_session': '1',
            'unit_price_million': '3', 'included': '1',
        })
        self.assertEqual(saved.status_code, 302)
        self.row.refresh_from_db()
        self.assertEqual(self.row.title, 'نام قدیمی لیپولیتیک')
        self.assertEqual(self.row.area, 'ناحیه ثبت‌شده قدیمی')
        self.assertEqual(self.row.quantity, 3)

    def test_new_lipolytic_must_be_selected_from_the_doctor_catalog(self):
        response = self.client.get(self.url, {'appointment': self.visit.pk})
        self.assertContains(response, 'data-quote-title-lipolytic')
        self.assertContains(response, 'data-quote-area-device')
        invalid = self.client.post(self.url, {
            'action': 'add_item', 'appointment_id': self.visit.pk,
            'kind': 'lipolytic', 'title': self.lipo_other.name, 'area': 'ران',
            'quantity': '1', 'unit_price_million': '4',
        })
        self.assertEqual(invalid.status_code, 302)
        self.assertEqual(self.plan.items.count(), 1)
        valid = self.client.post(self.url, {
            'action': 'add_item', 'appointment_id': self.visit.pk,
            'kind': 'lipolytic', 'title': self.lipo_local.name, 'area': 'ران',
            'quantity': '1', 'unit_price_million': '4',
        })
        self.assertEqual(valid.status_code, 302)
        self.assertEqual(self.plan.items.count(), 2)
        new_item = self.plan.items.get(source='consultant')
        self.assertEqual(new_item.title, self.lipo_local.name)
        self.assertEqual(new_item.area, 'ران')
        self.assertEqual(new_item.unit_price_toman, Decimal('4000000'))
