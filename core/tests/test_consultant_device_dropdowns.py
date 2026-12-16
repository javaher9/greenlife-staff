"""Consultant device choices must remain identical to the doctor's catalog."""
from datetime import time
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.doctor_views import _catalog_options, BODY_AREAS, DEVICE_OPTIONS
from core.models import (
    Branch, BranchDeviceTypeStatus, ConsultationPlan, ConsultationPlanItem,
    DeviceBaseTariff, DeviceTypeSchedule, EmployeeProfile, VisitAppointment,
)


class ConsultantDeviceDropdownTests(TestCase):
    def setUp(self):
        self.branch=Branch.objects.create(name='تست مشاور دستگاه')
        self.user=User.objects.create_user('consultant-device-choice',password='test')
        EmployeeProfile.objects.update_or_create(
            user=self.user,defaults={
                'branch':self.branch,'role':'consultant','is_active':True,
            },
        )
        DeviceBaseTariff.objects.update_or_create(
            pk=1, defaults={'price_toman':Decimal('6000000')},
        )
        self.device_a=DeviceTypeSchedule.objects.create(
            code='CD-CATALOG-1',name='Double Define test',is_active=True,
        )
        self.device_b=DeviceTypeSchedule.objects.create(
            code='CD-CATALOG-2',name='EM test',is_active=True,
        )
        self.disabled=DeviceTypeSchedule.objects.create(
            code='CD-CATALOG-X',name='Inactive device test',is_active=True,
        )
        BranchDeviceTypeStatus.objects.create(
            branch=self.branch,device_type=self.disabled,is_active=False,
        )
        self.visit=VisitAppointment.objects.create(
            branch=self.branch,full_name='بیمار تست',phone='09120002232',
            appointment_date=timezone.localdate(),appointment_time=time(10,15),
            status='arrived',care_stage='consultant',
        )
        self.plan=ConsultationPlan.objects.create(
            appointment=self.visit,consultant=self.user,status='draft',
        )
        self.row=ConsultationPlanItem.objects.create(
            plan=self.plan,kind='device',source='doctor',
            title=self.device_a.name,area='شکم و پهلو',
            quantity=2,unit_price_toman=3000000,
            doctor_snapshot={'title':self.device_a.name,'area':'شکم و پهلو','quantity':2},
        )
        self.client.force_login(self.user)
        self.url=reverse('consultant_sales_outcomes')

    def test_device_and_area_are_dropdowns_from_doctor_panel(self):
        response=self.client.get(self.url,{'appointment':self.visit.pk})
        self.assertEqual(response.status_code,200)
        names=[row['name'] for row in response.context['device_options']]
        doctor_names=[row['name'] for row in _catalog_options(
            'device',self.branch,DEVICE_OPTIONS
        )]
        self.assertEqual(names,doctor_names)
        self.assertIn(self.device_a.name,names)
        self.assertIn(self.device_b.name,names)
        self.assertNotIn(self.disabled.name,names)
        self.assertEqual(response.context['body_areas'],BODY_AREAS)
        self.assertContains(response,'<select name="title" class="consultant-device-choice"')
        self.assertContains(response,'<select name="area" class="consultant-device-choice"')
        self.assertContains(response,'value="EM test"')
        self.assertContains(response,'value="شکم و پهلو"')

    def test_selection_updates_quote_not_original_doctor_snapshot(self):
        response=self.client.post(self.url,{
            'action':'update_item','appointment_id':self.visit.pk,
            'item_id':self.row.pk,'title':self.device_b.name,
            'area':'ران','quantity':'2','units_per_session':'1',
            'unit_price_million':'3','included':'1',
        })
        self.assertEqual(response.status_code,302)
        self.row.refresh_from_db()
        self.assertEqual(self.row.title,self.device_b.name)
        self.assertEqual(self.row.area,'ران')
        self.assertEqual(self.row.doctor_snapshot['title'],self.device_a.name)

    def test_invalid_or_disabled_device_cannot_be_submitted_directly(self):
        for name in ('custom typed device',self.disabled.name):
            response=self.client.post(self.url,{
                'action':'update_item','appointment_id':self.visit.pk,
                'item_id':self.row.pk,'title':name,'area':'شکم و پهلو',
                'quantity':'2','unit_price_million':'3','included':'1',
            })
            self.assertEqual(response.status_code,302)
            self.row.refresh_from_db()
            self.assertEqual(self.row.title,self.device_a.name)

    def test_old_noncatalog_device_remains_selected_and_preserved(self):
        self.row.title='دستگاه قدیمی ثبت‌شده'
        self.row.area='ناحیه قدیمی'
        self.row.save(update_fields=['title','area'])
        response=self.client.get(self.url,{'appointment':self.visit.pk})
        self.assertContains(response,'ثبت‌شده قبلی: دستگاه قدیمی ثبت‌شده')
        self.assertContains(response,'ثبت‌شده قبلی: ناحیه قدیمی')
        saved=self.client.post(self.url,{
            'action':'update_item','appointment_id':self.visit.pk,
            'item_id':self.row.pk,'title':self.row.title,'area':self.row.area,
            'quantity':'3','unit_price_million':'3','included':'1',
        })
        self.assertEqual(saved.status_code,302)
        self.row.refresh_from_db()
        self.assertEqual(self.row.quantity,3)
        self.assertEqual(self.row.title,'دستگاه قدیمی ثبت‌شده')

    def test_new_device_option_uses_same_catalog(self):
        invalid=self.client.post(self.url,{
            'action':'add_item','appointment_id':self.visit.pk,
            'kind':'device','title':self.disabled.name,'area':'ران','quantity':'1',
        })
        self.assertEqual(invalid.status_code,302)
        self.assertEqual(self.plan.items.count(),1)
        valid=self.client.post(self.url,{
            'action':'add_item','appointment_id':self.visit.pk,
            'kind':'device','title':self.device_b.name,'area':'ران','quantity':'1',
        })
        self.assertEqual(valid.status_code,302)
        self.assertEqual(self.plan.items.count(),2)
        self.assertTrue(self.plan.items.filter(kind='device',title=self.device_b.name).exists())
