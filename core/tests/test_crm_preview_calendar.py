from django.test import TestCase
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from core.crm_batch_preview import build_preview, COLUMNS, FINANCE, review_summary_csv
from core.models import Branch, Country, FinancialTransaction, PatientProfile
from core.tests.test_crm_batch_preview import book


class CRMPreviewCalendarTests(TestCase):
    def setUp(self):
        ir,_=Country.objects.get_or_create(code='IR',defaults={'name_english':'Iran','name_local':'ایران'})
        tr,_=Country.objects.get_or_create(code='TR',defaults={'name_english':'Turkey','name_local':'ترکیه'})
        for name,country in [('Synthetic I',ir),('Synthetic T',tr),('Synthetic Unknown',None)]:
            Branch.objects.create(name=name,country=country)
        self.owner=User.objects.create_superuser('calendar-synthetic-owner',password='unused')
        self.profile=book(COLUMNS,[('001','Synthetic Person','CASE-1','09120000731','')])
        self.url=reverse('admin:core_farsicom_batch_preview')
    def finance(self,rows):
        return book(FINANCE,[('001',branch,paid,'1000','نقدی',receipt,'NULL','Synthetic Person','','','Source') for branch,paid,receipt in rows])
    def test_exact_country_and_raw_no_writes(self):
        finance=self.finance([('Synthetic I','2026-12-22','2026-12-23'),('Synthetic T','2026-12-22','2026-12-23'),('Synthetic Unknown','2026-12-22','2026-12-23'),('Unmatched Branch','NULL','2026-12-23'),('Synthetic I','not-a-date','2026-99-99')])
        r=build_preview(self.profile,finance)
        rows=r['finance'];self.assertEqual(rows[0]['data'][2:6],['2026-12-22','1000','نقدی','2026-12-23'])
        self.assertEqual(rows[0]['display_data'][2:6],['1405/10/01','1000','نقدی','1405/10/02'])
        self.assertEqual(rows[1]['display_data'][2:6],['2026/12/22','1000','نقدی','2026/12/23'])
        self.assertEqual(rows[2]['display_data'][2],'تقویم نامشخص؛ متن منبع: 2026-12-22')
        self.assertEqual(rows[3]['display_data'][2],'—'); self.assertIn('تقویم نامشخص',rows[3]['display_data'][5])
        self.assertIn('متن منبع: not-a-date',rows[4]['display_data'][2]);self.assertIn('تاریخ فیش نیازمند بررسی',rows[4]['issues'])
        self.assertEqual(r['total'],5000);self.assertNotIn('2026-12-22',review_summary_csv(r));self.assertEqual(FinancialTransaction.objects.count(),0);self.assertEqual(PatientProfile.objects.count(),0)
    def test_actual_iran_preview_html_uses_display_not_raw(self):
        self.client.force_login(self.owner)
        r=self.client.post(self.url,{'action':'preview','profiles':SimpleUploadedFile('synthetic-p.xlsx',self.profile),'finance':SimpleUploadedFile('synthetic-f.xlsx',self.finance([('Synthetic I','2026-12-22','2026-12-23')]))})
        self.assertContains(r,'1405/10/01');self.assertContains(r,'1405/10/02');self.assertNotContains(r,'2026-12-22');self.assertNotContains(r,'2026-12-23')
        self.assertContains(r,'متن اصلی یا فایل و مانیفست تغییر نمی‌کنند');self.assertEqual(FinancialTransaction.objects.count(),0)
