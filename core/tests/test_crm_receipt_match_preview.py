import csv
from io import StringIO,BytesIO
from zipfile import ZipFile
from xml.etree import ElementTree as ET
from datetime import datetime,date,time,timezone as tz
from decimal import Decimal
from django.test import TestCase
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from core.crm_batch_preview import build_preview,COLUMNS,FINANCE,review_summary_csv
from core.models import Branch,Country,PatientProfile,FinancialTransaction,VisitAppointment,ReferralLead
from core.tests.test_crm_batch_preview import book

class ExactPaymentCandidatePreviewTests(TestCase):
    def setUp(self):
        ir,_=Country.objects.get_or_create(code='IR',defaults={'name_local':'ایران','name_english':'Iran'})
        tr,_=Country.objects.get_or_create(code='TR',defaults={'name_local':'ترکیه','name_english':'Turkey'})
        self.branch=Branch.objects.create(name='Synthetic I',country=ir)
        self.other=Branch.objects.create(name='Synthetic Other',country=ir)
        self.turkey=Branch.objects.create(name='Synthetic T',country=tr)
        self.p=PatientProfile.objects.create(full_name='Synthetic Patient A',phone='09120000199',case_number='SYNTH-CASE-A',crm_id='SYNTH-CODE-A',farsicom_status='won')
        self.pfile=book(COLUMNS,[('SYNTH-CODE-A','Synthetic Patient A','SYNTH-CASE-A','09120000199','')])
        self.when=datetime(2026,12,20,20,45,tzinfo=tz.utc)  # 21 Dec Tehran
    def row(self,amount='12345',day='2026-12-21',method='Pos S',code='SYNTH-CODE-A',branch='Synthetic I'):
        return (code,branch,'NULL',amount,method,day,'NULL','Synthetic Patient A','','','')
    def finance(self,*rows):
        return book(FINANCE,list(rows))
    def create_tx(self,amount=123450,method='Pos H',branch=None,source='crm',ref='SYNTH-CODE-A',status='approved',**kw):
        return FinancialTransaction.objects.create(amount=Decimal(amount),occurred_at=self.when,
            branch=branch or self.other,entry_type='inc',review_status=status,source=source,
            payment_method=method,patient_ref=ref,person_name='Synthetic Ledger Name',**kw)
    def diag(self,*rows):
        return build_preview(self.pfile,self.finance(*rows))
    def test_exact_amount_tehran_date_and_secondary_method_branch(self):
        self.create_tx()  # exact IRR and Tehran day, wrong method and branch still candidate
        self.create_tx(amount=12345) # wrong currency units; must not match
        self.create_tx(status='cancelled')
        self.create_tx(amount=123451) # one rial difference
        r=self.diag(self.row())
        d=r['finance'][0]['match_diagnostic']
        self.assertEqual((d['candidate_count'],d['approved_count'],d['cancelled_count'],d['branch_match_count'],d['method_match_count']),(1,1,1,0,0))
        self.assertEqual(d['status'],'one_candidate')
        self.assertEqual(r['payment_match_summary']['distinct_active_candidates'],1)
        self.assertEqual(self.diag(self.row(day='2026-12-20'))['finance'][0]['match_diagnostic']['candidate_count'],0)
        self.assertEqual(FinancialTransaction.objects.count(),4)
    def test_source_rows_independent_same_key_multiple_distinct_candidates(self):
        self.create_tx()
        r=self.diag(self.row(),self.row(method='Pos H',branch='Synthetic Other'))
        for d in [r['finance'][i]['match_diagnostic'] for i in range(2)]:
            self.assertEqual(d['source_group_rows'],[2,3])
            self.assertEqual((d['source_group_size'],d['candidate_count'],d['status']),(2,1,'shared_key_group_review'))
        self.assertEqual(r['payment_match_summary']['distinct_active_candidates'],1)
        self.create_tx(status='pending')
        r=self.diag(self.row(),self.row())
        self.assertEqual(r['payment_match_summary']['source_rows'],2)
        self.assertEqual(r['payment_match_summary']['distinct_active_candidates'],2)
        self.assertEqual(r['finance'][0]['match_diagnostic']['unapproved_count'],1)
        self.assertEqual(self.diag(self.row())['finance'][0]['match_diagnostic']['status'],'multiple_candidates')
        self.assertEqual(FinancialTransaction.objects.count(),2)
    def test_identity_conflict_or_nonexact_source_held(self):
        self.create_tx()
        pfile=book(COLUMNS,[('SYNTH-CODE-A','Synthetic Patient A','SYNTH-CASE-A','09120000188','')])
        r=build_preview(pfile,self.finance(self.row()))
        self.assertEqual(r['finance'][0]['match_diagnostic']['status'],'identity_hold')
        for q in (self.row(code='UNKNOWN-CODE'),self.row(code='SYNTH-CODE-A',amount='1.5'),self.row(day='1405-10-02'),self.row(branch='Synthetic T')):
            d=self.diag(q)['finance'][0]['match_diagnostic']
            self.assertIn(d['status'],('identity_hold','date_amount_hold','non_iran_hold'))
            self.assertEqual(d['candidate_count'],0)
    def test_manual_appointment_and_structured_ref_without_name_guess(self):
        appt=VisitAppointment.objects.create(branch=self.branch,full_name='Synthetic Appointment',phone=self.p.phone,appointment_date=date(2026,12,21),appointment_time=time(10),status='completed')
        self.create_tx(source='manual',ref='Synthetic Name',appointment=appt)
        self.create_tx(source='manual',ref='Synthetic Name') # no authority, never guessed
        self.create_tx(source='manual',ref=f'patient:{self.p.pk}',raw_data={'payment_kind':'call_center_deposit'})
        self.create_tx(source='manual',ref='SYNTH-CODE-A',raw_data={'payment_kind':'call_center_deposit'}) # deposit ref numeric/lead semantics, not CRM
        d=self.diag(self.row())['finance'][0]['match_diagnostic']
        self.assertEqual((d['candidate_count'],d['status']),(2,'multiple_candidates'))
    def test_direct_ref_conflicting_appointment_held(self):
        appt=VisitAppointment.objects.create(branch=self.branch,full_name='Synthetic Other',phone='09120000178',appointment_date=date(2026,12,21),appointment_time=time(10),status='completed')
        self.create_tx(appointment=appt)
        d=self.diag(self.row())['finance'][0]['match_diagnostic']
        self.assertEqual((d['candidate_count'],d['identity_conflict_count'],d['status']),(0,1,'identity_link_hold'))
    def test_source_country_must_be_explicit_iran_and_candidate_location_holds(self):
        unknown=Branch.objects.create(name='Synthetic Unknown Country',country=None)
        self.create_tx()
        self.create_tx(branch=self.turkey)
        self.create_tx(branch=unknown)
        # Exact identity/day/amount outside Iran or with no verified country
        # is reported, excluded from Iranian candidate counts and causes hold.
        d=self.diag(self.row())['finance'][0]['match_diagnostic']
        self.assertEqual((d['candidate_count'],d['candidate_non_ir_count'],d['candidate_unknown_country_count'],d['status']),
                         (1,1,1,'candidate_location_hold'))
        for b in ('Synthetic Unknown Country','Unmatched synthetic branch',''):
            d=self.diag(self.row(branch=b))['finance'][0]['match_diagnostic']
            self.assertEqual((d['status'],d['candidate_count']),('source_location_hold',0))
        self.assertEqual(self.diag(self.row(branch='Synthetic T'))['finance'][0]['match_diagnostic']['status'],'non_iran_hold')
        self.assertEqual(FinancialTransaction.objects.count(),3)

    def test_primary_parser_errors_held_secondary_method_error_not_guessed(self):
        # Build workbook text whose numeric cell retains the exact code/day,
        # but whose Excel type/style is invalid according to read_rows().
        # The diagnostic must honor parser errors, not merely matching text.
        ns='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
        def replace(raw,col,value,formula=False):
            with ZipFile(BytesIO(raw)) as z:
                grid=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
            cell=next(c for c in grid.iter(ns+'c') if c.get('r')==col+'2')
            if formula:
                ET.SubElement(cell,ns+'f').text='1+1'
            else:
                for child in list(cell):cell.remove(child)
                cell.set('t','n');cell.set('s','1');ET.SubElement(cell,ns+'v').text=value
            styles=ET.Element(ns+'styleSheet');xfs=ET.SubElement(styles,ns+'cellXfs')
            ET.SubElement(xfs,ns+'xf',numFmtId='0')
            ET.SubElement(xfs,ns+'xf',numFmtId='2')
            out=BytesIO()
            with ZipFile(out,'w') as z:
                z.writestr('xl/worksheets/sheet1.xml',ET.tostring(grid))
                z.writestr('xl/styles.xml',ET.tostring(styles))
            return out.getvalue()
        numeric=PatientProfile.objects.create(full_name='Synthetic Numeric',phone='09120000177',
                case_number='SYNTH-CASE-N',crm_id='00001',farsicom_status='won')
        np=book(COLUMNS,[('00001','Synthetic Numeric','SYNTH-CASE-N','09120000177','')])
        self.create_tx(ref='00001')
        nf=self.finance(self.row(code='00001'))
        normal=build_preview(np,nf)['finance'][0]['match_diagnostic']
        self.assertEqual(normal['candidate_count'],1)
        malformed=replace(nf,'A','00001')
        d=build_preview(np,malformed)['finance'][0]['match_diagnostic']
        self.assertEqual((d['status'],d['candidate_count']),('identity_hold',0))
        self.create_tx()
        regular=self.finance(self.row())
        bad_day=replace(regular,'F','2026-12-21')
        d=build_preview(self.pfile,bad_day)['finance'][0]['match_diagnostic']
        self.assertEqual((d['status'],d['candidate_count']),('date_amount_hold',0))
        amount_formula=replace(regular,'D','12345',formula=True)
        self.assertEqual(build_preview(self.pfile,amount_formula)['finance'][0]['match_diagnostic']['status'],'date_amount_hold')
        method_formula=replace(regular,'E','Pos S',formula=True)
        d=build_preview(self.pfile,method_formula)['finance'][0]['match_diagnostic']
        self.assertEqual((d['status'],d['candidate_count'],d['method_match_count']),('one_candidate',1,None))
        self.assertEqual(FinancialTransaction.objects.count(),2)

    def test_redacted_export_no_pii_and_permissions_unchanged(self):
        self.create_tx()
        owner=User.objects.create_superuser('synthetic-match-owner',password='unused')
        denied=User.objects.create_user('synthetic-match-denied',password='unused',is_staff=True)
        payload=lambda action: {'action':action,'profiles':SimpleUploadedFile('synthetic-p.xlsx',self.pfile),
                    'finance':SimpleUploadedFile('synthetic-f.xlsx',self.finance(self.row(),self.row()))}
        self.client.force_login(denied)
        url=reverse('admin:core_farsicom_batch_preview')
        self.assertEqual(self.client.post(url,payload('preview')).status_code,403)
        self.client.force_login(owner)
        self.assertContains(self.client.post(url,payload('preview')),'تطبیق دقیق فیش‌ها')
        result=self.client.post(url,payload('summary'))
        self.assertEqual(result.status_code,200);self.assertIn('no-store',result['Cache-Control'])
        for secret in ('SYNTH-CODE-A','Synthetic Patient A','Synthetic Ledger Name','09120000199','123450','2026-12-21'):
            self.assertNotContains(result,secret)
        rows=list(csv.reader(StringIO(result.content.decode('utf-8-sig'))))
        self.assertTrue(all(len(row)==len(rows[0]) for row in rows))
        self.assertEqual(self.client.post(url,payload('apply')).status_code,400)
        self.assertEqual(FinancialTransaction.objects.count(),1)
        self.assertEqual(PatientProfile.objects.count(),1)
