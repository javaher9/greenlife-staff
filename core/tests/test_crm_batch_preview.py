from io import BytesIO
from zipfile import ZipFile
from xml.etree import ElementTree as ET
from django.contrib.auth.models import User,Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from core.crm_batch_preview import build_preview, COLUMNS, FINANCE
from core.models import PatientProfile, ReferralLead, FinancialTransaction, Branch

NS='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
def book(headers,rows):
    def tag(v):return '{'+NS+'}'+v
    root=ET.Element(tag('worksheet'));data=ET.SubElement(root,tag('sheetData'))
    for n,values in enumerate([headers,*rows],1):
        row=ET.SubElement(data,tag('row'),r=str(n))
        for i,v in enumerate(values):
            cell=ET.SubElement(row,tag('c'),r=chr(65+i)+str(n),t='inlineStr')
            inside=ET.SubElement(cell,tag('is'));ET.SubElement(inside,tag('t')).text=str(v)
    b=BytesIO()
    with ZipFile(b,'w') as z:z.writestr('xl/worksheets/sheet1.xml',ET.tostring(root))
    return b.getvalue()

class CRMPreviewTests(TestCase):
    def setUp(self):
        self.owner=User.objects.create_superuser('owner-synthetic',password='unused')
        self.operator=User.objects.create_user('operator-synthetic',password='unused',is_staff=True)
        self.branch=Branch.objects.create(name='Synthetic branch')
        self.profile=book(COLUMNS,[('00001','Synthetic One','CASE-1','09120000401',''),('00002','Synthetic Two','CASE-2','09120000402,09120000403','')])
        sample=('00001','Synthetic branch','NULL','2000000','نقدی','2026-12-22','NULL','Synthetic One','Synthetic Doctor','Synthetic Flower','Source')
        self.finance=book(FINANCE,[sample,sample,('00002','Synthetic branch','NULL','','نقدی','2026-12-22','NULL','Synthetic Two','','','Source')])
        self.url=reverse('admin:core_farsicom_batch_preview')
    def payload(self,action='preview'):
        return {'action':action,'profiles':SimpleUploadedFile('profiles.xlsx',self.profile),'finance':SimpleUploadedFile('finance.xlsx',self.finance)}
    def test_report_detects_conflicts_and_keeps_records_unchanged(self):
        PatientProfile.objects.create(full_name='Synthetic One',phone='09120000401',crm_id='00001',case_number='CASE-1',farsicom_status='won')
        r=build_preview(self.profile,self.finance)
        self.assertEqual((r['profile_count'],r['finance_count'],r['eligible'],r['common_count'],r['total']),(2,3,2,2,4000000))
        self.assertIn('تکرار', ' '.join(r['finance'][0]['issues']))
        self.assertIn('موبایل', ' '.join(r['profiles'][1]['issues']))
        self.assertEqual(PatientProfile.objects.count(),1);self.assertEqual(FinancialTransaction.objects.count(),0);self.assertEqual(ReferralLead.objects.count(),0)
    def test_operator_group_preview_only_and_no_apply(self):
        self.client.force_login(self.operator)
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.operator.groups.add(Group.objects.create(name='crm_import_preview'))
        self.assertEqual(self.client.get(self.url).status_code,200)
        r=self.client.post(self.url,self.payload());self.assertContains(r,'هیچ ثبت نهایی انجام نشده است.')
        self.assertEqual(self.client.post(self.url,self.payload('apply')).status_code,400)
        self.assertEqual(PatientProfile.objects.count(),0);self.assertEqual(FinancialTransaction.objects.count(),0);self.assertEqual(ReferralLead.objects.count(),0)
    def test_duplicate_ids_missing_headers_untrusted_plain_files(self):
        self.client.force_login(self.owner)
        d=self.payload();d['profiles']=SimpleUploadedFile('bad.xlsx',b'not a workbook')
        self.assertEqual(self.client.post(self.url,d).status_code,400)
        d=self.payload();d['profiles']=SimpleUploadedFile('bad.xlsx',book(('bad',),[('value',)]))
        self.assertEqual(self.client.post(self.url,d).status_code,400)
        self.assertEqual(PatientProfile.objects.count(),0)
    def test_new_profile_does_not_require_independent_staff_history(self):
        r=build_preview(self.profile,self.finance)
        self.assertEqual(r['profiles'][0]['action'],'قابل ایجاد')
        self.assertEqual(r['profiles'][1]['action'],'نیازمند بررسی')
        self.assertNotIn('تاریخ پرداخت نامشخص',r['finance'][0]['issues'])
        self.assertNotIn('علت دریافت نامشخص',r['finance'][0]['issues'])
        self.assertNotIn('روش کلی پرداخت، حساب مقصد قطعی نیست',r['finance'][0]['issues'])
        self.assertEqual(r['finance'][0]['eligible'],True)
        self.assertEqual(PatientProfile.objects.count(),0)
    def test_existing_different_mobile_is_real_conflict(self):
        PatientProfile.objects.create(full_name='Synthetic One',phone='09120000409',crm_id='00001',case_number='CASE-1')
        r=build_preview(self.profile,self.finance)
        self.assertEqual(r['profiles'][0]['action'],'نیازمند بررسی')
        self.assertIn('تعارض',r['profiles'][0]['issues'][0])
    def test_optional_finance_fields_are_not_required(self):
        p=book(COLUMNS,[('00001','Synthetic One','CASE-1','09120000401','')])
        f=book(('CustomerId','کلینیک','تاریخ فیش پرداختی','مبلغ فیش پرداختی','نحوه پرداخت فیش'),[('00001','Synthetic branch','2026-12-22','2000000','نقدی')])
        r=build_preview(p,f)
        self.assertTrue(r['finance'][0]['eligible'])
        self.assertEqual(r['finance_clear'],1)
        self.assertEqual(r['total'],2000000)
        self.assertEqual(r['finance'][0]['issues'],[])
