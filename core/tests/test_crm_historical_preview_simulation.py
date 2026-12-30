from django.test import TestCase,override_settings
from django.contrib.auth.models import User,Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from core.crm_batch_preview import build_preview,COLUMNS,FINANCE,review_summary_csv
from core.crm_scoped_payment_mapping import approved_pair,manifest_rule
from core.farsicom_approved_batch import apply_enabled
from core.models import Branch,Country,PatientProfile,FinancialTransaction,ReferralLead
from core.tests.test_crm_batch_preview import book


@override_settings(CRM_APPROVED_BATCH_APPLY_ENABLED=False,CRM_HISTORICAL_POS_S_SHA_PAIRS='',CRM_HISTORICAL_CC_G_SHA_PAIRS='')
class HistoricalPreviewSimulationTests(TestCase):
    def setUp(self):
        ir,_=Country.objects.get_or_create(code='IR',defaults={'name_english':'Iran','name_local':'ایران'})
        tr,_=Country.objects.get_or_create(code='TR',defaults={'name_english':'Turkey','name_local':'ترکیه'})
        Branch.objects.create(name='Synthetic I',country=ir);Branch.objects.create(name='Synthetic T',country=tr)
        Branch.objects.create(name='Synthetic Unknown',country=None)
        self.p=book(COLUMNS,[('001','Synthetic Person','CASE-1','09120000731','')])
        source=[('Synthetic I','2026-12-20','کارتخوان'),('Synthetic I','2026-12-21','کارت به کارت'),('Synthetic I','2026-12-22','کارتخوان'),('Synthetic I','bad-date','کارتخوان'),('Synthetic I','2026-12-20','درگاه آنلاین'),('Synthetic T','2026-12-20','کارتخوان'),('Synthetic Unknown','2026-12-20','کارت به کارت'),('Synthetic I','1405-10-02','کارتخوان')]
        self.f=book(FINANCE,[('001',branch,'NULL','1000',method,day,'NULL','Synthetic Person','','','Source') for branch,day,method in source])
        self.owner=User.objects.create_superuser('historical-synthetic-owner',password='unused')
        self.denied=User.objects.create_user('historical-synthetic-denied',password='unused',is_staff=True)
        self.url=reverse('admin:core_farsicom_batch_preview')
    def payload(self,**kwargs):
        return {'profiles':SimpleUploadedFile('synthetic-p.xlsx',self.p),'finance':SimpleUploadedFile('synthetic-f.xlsx',self.f),**kwargs}
    def test_explicit_only_before_cutover_no_write(self):
        base=build_preview(self.p,self.f); sim=build_preview(self.p,self.f,simulate_historical=True)
        self.assertEqual((base['scoped_pos_s_rows'],base['scoped_cc_g_rows']),(0,0));self.assertEqual((sim['scoped_pos_s_rows'],sim['scoped_cc_g_rows']),(1,1))
        self.assertEqual([x['proposed_method'] for x in sim['finance']],['POS-S','CC-G','','','','','','']);self.assertIn('متن منبع: 1405-10-02',sim['finance'][-1]['display_data'][5])
        self.assertEqual([x['data'] for x in sim['finance']],[x['data'] for x in base['finance']]);self.assertEqual(sim['total'],base['total']);self.assertEqual(sim['eligible'],base['eligible'])
        self.assertEqual(sim['finance_clear']-base['finance_clear'],2)
        self.assertIsNone(approved_pair(self.p,self.f));self.assertFalse(apply_enabled());self.assertIsNone(manifest_rule({},self.p,self.f))
        for model in (PatientProfile,FinancialTransaction,ReferralLead):self.assertEqual(model.objects.count(),0)
        self.assertNotIn('Synthetic Person',review_summary_csv(sim));self.assertNotIn('09120000731',review_summary_csv(sim))
    def test_existing_auth_and_checkbox_not_apply(self):
        self.client.force_login(self.denied);self.assertEqual(self.client.post(self.url,self.payload(action='preview',simulate_historical='1')).status_code,403)
        self.client.force_login(self.owner)
        r=self.client.post(self.url,self.payload(action='preview',simulate_historical='1'));self.assertContains(r,'شبیه‌سازی تاریخی (بدون مجوز ثبت)');self.assertContains(r,'روش پیشنهادی (فقط بررسی)');self.assertContains(r,'کارتخوان');self.assertContains(r,'POS-S')
        self.assertEqual(self.client.post(self.url,self.payload(action='apply',simulate_historical='1')).status_code,400)
        self.assertEqual(self.client.post(self.url,self.payload(action='preview',simulate_historical='invalid')).status_code,400)
        d=self.client.post(self.url,self.payload(action='summary',simulate_historical='1'));self.assertEqual(d.status_code,200);self.assertIn('no-store',d['Cache-Control']);self.assertNotContains(d,'Synthetic Person')
        self.assertEqual(FinancialTransaction.objects.count(),0);self.assertEqual(PatientProfile.objects.count(),0)
