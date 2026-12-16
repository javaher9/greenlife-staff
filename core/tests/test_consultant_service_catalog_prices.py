"""Correct tariff display and no stale 210 on a different lipolytic selection."""
from datetime import time
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Branch, ConsultationPlan, ConsultationPlanItem, DeviceBaseTariff,
    DeviceTypeSchedule, EmployeeProfile, TreatmentCatalogItem, VisitAppointment,
)


class ConsultantServiceCatalogPriceTests(TestCase):
    def setUp(self):
        self.branch=Branch.objects.create(name='Catalog price branch')
        self.user=User.objects.create_user('consultant-price-check',password='test')
        EmployeeProfile.objects.update_or_create(
            user=self.user,defaults={
                'branch':self.branch,'role':'consultant','is_active':True,
            },
        )
        DeviceBaseTariff.objects.update_or_create(
            pk=1, defaults={'price_toman':Decimal('6000000')},
        )
        # Main migrations may already seed DIF70 in the test database.
        self.define,_=DeviceTypeSchedule.objects.update_or_create(
            code='DIF70',defaults={'name':'Double Define','is_active':True},
        )
        self.em,_=DeviceTypeSchedule.objects.update_or_create(
            code='PRICETEST-EM',defaults={'name':'EM','is_active':True},
        )
        self.first=TreatmentCatalogItem.objects.create(
            name='مزو لیپولیتیک نوع اول',category='lipolytic',branch=None,
            is_active=True,price_toman=Decimal('210000000'),
        )
        self.second=TreatmentCatalogItem.objects.create(
            name='مزو لیپولیتیک نوع دوم',category='lipolytic',branch=None,
            is_active=True,price_toman=Decimal('165000000'),
        )
        self.unpriced=TreatmentCatalogItem.objects.create(
            name='مزو لیپولیتیک بدون تعرفه',category='lipolytic',branch=None,
            is_active=True,price_toman=None,
        )
        self.appt=VisitAppointment.objects.create(
            branch=self.branch,full_name='بیمار تعرفه تست',
            phone='09120003427',appointment_date=timezone.localdate(),
            appointment_time=time(10,30),status='arrived',care_stage='consultant',
        )
        self.plan=ConsultationPlan.objects.create(
            appointment=self.appt,consultant=self.user,status='draft',
        )
        self.row=ConsultationPlanItem.objects.create(
            plan=self.plan,kind='lipolytic',source='doctor',
            title=self.first.name,area='شکم و پهلو',
            quantity=2,unit_price_toman=Decimal('210000000'),
            doctor_snapshot={
                'title':self.first.name,'area':'شکم و پهلو','quantity':2,
            },
        )
        self.client.force_login(self.user)
        self.url=reverse('consultant_sales_outcomes')

    def test_device_and_lipolytic_dropdown_show_exact_prices(self):
        page=self.client.get(self.url,{'appointment':self.appt.pk})
        self.assertEqual(page.status_code,200)
        lipo={x['name']:x for x in page.context['lipolytic_options']}
        devices={x['name']:x for x in page.context['device_options']}
        self.assertEqual(lipo[self.first.name]['price_million'],'210')
        self.assertEqual(lipo[self.second.name]['price_million'],'165')
        self.assertEqual(lipo[self.unpriced.name]['price_million'],'')
        self.assertEqual(devices['Double Define']['price_million'],'12')
        self.assertEqual(devices['EM']['price_million'],'6')
        self.assertContains(page,'مزو لیپولیتیک نوع اول — 210 میلیون تومان')
        self.assertContains(page,'مزو لیپولیتیک نوع دوم — 165 میلیون تومان')
        self.assertContains(page,'مزو لیپولیتیک بدون تعرفه — تعرفه ثبت نشده')
        self.assertContains(page,'Double Define — 12 میلیون تومان')
        self.assertContains(page,'EM — 6 میلیون تومان')
        self.assertContains(page,'data-price-million="165"')
        self.assertContains(page,'data-quote-title-lipolytic')

    def test_switching_lipolytic_ignores_stale_210_submitted_by_browser(self):
        result=self.client.post(self.url,{
            'action':'update_item','appointment_id':self.appt.pk,
            'item_id':self.row.pk,'title':self.second.name,
            'area':'ران','quantity':'2','units_per_session':'1',
            'unit_price_million':'210','included':'1',
        })
        self.assertEqual(result.status_code,302)
        self.row.refresh_from_db()
        self.plan.refresh_from_db()
        self.assertEqual(self.row.title,self.second.name)
        self.assertEqual(self.row.unit_price_toman,Decimal('165000000'))
        self.assertEqual(self.row.line_total_toman,Decimal('330000000'))
        self.assertEqual(self.plan.final_amount_toman,Decimal('330000000'))
        self.assertEqual(self.row.doctor_snapshot['title'],self.first.name)

    def test_unchanged_treatment_preserves_approved_negotiated_unit_amount(self):
        response=self.client.post(self.url,{
            'action':'update_item','appointment_id':self.appt.pk,
            'item_id':self.row.pk,'title':self.first.name,
            'area':'شکم و پهلو','quantity':'2','units_per_session':'1',
            'unit_price_million':'190','included':'1',
        })
        self.assertEqual(response.status_code,302)
        self.row.refresh_from_db()
        self.assertEqual(self.row.unit_price_toman,Decimal('190000000'))

    def test_adding_lipolytic_uses_actual_catalog_not_stale_posted_price(self):
        response=self.client.post(self.url,{
            'action':'add_item','appointment_id':self.appt.pk,
            'kind':'lipolytic','title':self.second.name,'area':'ران',
            'quantity':'1','unit_price_million':'210',
        })
        self.assertEqual(response.status_code,302)
        new=self.plan.items.get(source='consultant')
        self.assertEqual(new.unit_price_toman,Decimal('165000000'))

    def test_missing_tariff_does_not_inherit_210_and_requires_explicit_price(self):
        response=self.client.post(self.url,{
            'action':'add_item','appointment_id':self.appt.pk,
            'kind':'lipolytic','title':self.unpriced.name,
            'area':'ران','quantity':'1','unit_price_million':'',
        })
        self.assertEqual(response.status_code,302)
        self.assertFalse(self.plan.items.filter(source='consultant').exists())
        response=self.client.post(self.url,{
            'action':'add_item','appointment_id':self.appt.pk,
            'kind':'lipolytic','title':self.unpriced.name,
            'area':'ران','quantity':'1','unit_price_million':'150',
        })
        self.assertEqual(response.status_code,302)
        self.assertEqual(
            self.plan.items.get(source='consultant').unit_price_toman,
            Decimal('150000000'),
        )
