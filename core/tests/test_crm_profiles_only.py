"""Synthetic-only fixtures. No production source rows or credentials."""
import json
from hashlib import sha256
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase,override_settings
from django.urls import reverse
from core.crm_batch_preview import COLUMNS,read_rows
from core.crm_profiles_only import preview_profiles,apply_profiles,profile_row_digest
from core.models import (PatientProfile,Branch,FinancialTransaction,ReferralLead,VisitAppointment,PatientCareNote,PatientDietProgram,PatientDeviceProgram,PatientLipolyticProgram,SmsMessageLog,SmsScheduledMessage,AuditLog)
from core.tests.test_crm_batch_preview import book

@override_settings(CRM_APPROVED_BATCH_APPLY_USERNAMES='profiles-synthetic-owner',CRM_PROFILES_ONLY_USERNAMES='profiles-synthetic-owner',CRM_PROFILES_ONLY_APPLY_ENABLED=False)
class ProfilesOnlyTests(TestCase):
    def setUp(self):
        self.owner=User.objects.create_superuser('profiles-synthetic-owner',password='unused')
        self.other=User.objects.create_superuser('profiles-synthetic-other',password='unused')
        self.branch=Branch.objects.create(name='Synthetic branch')
        self.p=book(COLUMNS,[('001','Synthetic One','CASE-1','09120000701',''),('002','Synthetic Two','CASE-2','09120000702','')])
        self.f=book(('CustomerId','کلینیک','ورودی سرنخ'),[('001','Synthetic branch',' Exact source '),('001','Synthetic branch',' Exact source '),('002','Synthetic branch','Other A'),('002','Synthetic branch','Other B')])
        self.m={'schema':1,'mode':'profiles_only','profile_sha256':sha256(self.p).hexdigest(),'finance_sha256':sha256(self.f).hexdigest(),'owner_approved':True,'approval_ref':'SYNTH-REFERENCE','profiles':[{'row':n,'crm_id':v['کد مشتری'],'row_sha256':profile_row_digest(v),'home_branch':'Synthetic branch','branch_reviewed':True,'identity_reviewed':True,'source_clinic_rows':([2,3] if n==2 else [4,5])} for n,v,e in read_rows(self.p,COLUMNS)]}
        self.url=reverse('admin:core_farsicom_profiles_only')
    def raw(self):return json.dumps(self.m).encode()
    def enable(self):return override_settings(CRM_PROFILES_ONLY_APPLY_ENABLED=True,CRM_PROFILES_ONLY_APPROVED_MANIFEST_SHA256=sha256(self.raw()).hexdigest())
    def preview(self):return preview_profiles(self.p,self.f,self.raw())
    def apply(self,digest,actor=None):return apply_profiles(self.p,self.f,self.raw(),actor=actor or self.owner,approved=True,expected_digest=digest)
    def payload(self,**kw):return {'profiles':SimpleUploadedFile('p.xlsx',self.p),'finance':SimpleUploadedFile('f.xlsx',self.f),'manifest':SimpleUploadedFile('m.json',self.raw()),**kw}
    def counts(self):return tuple(m.objects.count() for m in (FinancialTransaction,ReferralLead,VisitAppointment,PatientCareNote,PatientDietProgram,PatientDeviceProgram,PatientLipolyticProgram,SmsMessageLog,SmsScheduledMessage))
    def test_create_preserve_source_and_replay_no_financial_writes(self):
        counts=self.counts();p=self.preview();self.assertEqual(p['issues'],[]);self.assertEqual(p['summary']['create'],2)
        self.assertEqual(p['plans']['001']['changes']['farsicom_source'],' Exact source ')
        self.assertNotIn('farsicom_source',p['plans']['002']['changes']);self.assertEqual(p['rows'][1]['source_status'],'review')
        with self.assertRaises(PermissionDenied):self.apply(p['digest'])
        with self.enable():
            with self.assertRaises(PermissionDenied):self.apply(p['digest'],self.other)
            self.assertEqual(self.apply(p['digest'])['profiles_created'],2)
            with self.assertRaises(ValueError):self.apply(p['digest'])
            current=self.preview();self.assertEqual(current['summary']['unchanged'],2)
            self.assertEqual(self.apply(current['digest'])['profiles_unchanged'],2)
        self.assertEqual(self.counts(),counts);self.assertEqual(PatientProfile.objects.count(),2)
        self.assertEqual(PatientProfile.objects.get(crm_id='001').farsicom_source,' Exact source ')
        self.assertEqual(AuditLog.objects.filter(action='farsicom_profiles_only').count(),2)
    def test_bad_manifest_or_pair_and_branch_stop(self):
        self.m['profiles'][0]['source_clinic_rows']=[2];self.assertTrue(self.preview()['issues'])
        self.m['profiles'][0]['source_clinic_rows']=[2,3];self.m['profiles'][0]['branch_reviewed']=False
        with self.assertRaises(ValueError):self.preview()
        self.m['profiles'][0]['branch_reviewed']=True;self.m['receipts']=[]
        with self.assertRaises(ValueError):self.preview()
        del self.m['receipts'];self.m['finance_sha256']='0'*64
        with self.assertRaises(ValueError):self.preview()
        self.assertEqual(PatientProfile.objects.count(),0)
    def test_stale_live_identity_and_explicit_manifest_guard(self):
        plan=self.preview()
        with override_settings(CRM_PROFILES_ONLY_APPLY_ENABLED=True,CRM_PROFILES_ONLY_APPROVED_MANIFEST_SHA256='0'*64):
            with self.assertRaises(PermissionDenied):self.apply(plan['digest'])
        PatientProfile.objects.create(full_name='Synthetic mismatch',phone='09120000701',crm_id='different')
        with self.enable():
            with self.assertRaises(ValueError):self.apply(plan['digest'])
        self.assertEqual(PatientProfile.objects.count(),1)
    def test_route_flag_gates_signed_token_and_reupload(self):
        self.client.force_login(self.other);self.assertEqual(self.client.get(self.url).status_code,403)
        self.client.force_login(self.owner);r=self.client.post(self.url,self.payload(action='preview'));self.assertEqual(r.status_code,200);self.assertFalse(r.context.get('review_token'))
        with self.enable():
            r=self.client.post(self.url,self.payload(action='preview'));self.assertEqual(r.status_code,200);token=r.context['review_token'];self.assertTrue(token)
            r=self.client.post(self.url,self.payload(action='apply',confirm='approve-profile-only',review_token='invalid'));self.assertEqual(r.status_code,400)
            r=self.client.post(self.url,self.payload(action='apply',confirm='approve-profile-only',review_token=token));self.assertEqual(r.status_code,200);self.assertEqual(r.context['applied']['profiles_created'],2)
            r=self.client.post(self.url,self.payload(action='apply',confirm='approve-profile-only',review_token=token));self.assertEqual(r.status_code,400)
        self.assertEqual(PatientProfile.objects.count(),2)
    def test_fill_only_preserves_known_nonblank_source_and_rejects_bad_row_hash(self):
        patient=PatientProfile.objects.create(full_name='Synthetic One',phone='09120000701',crm_id='001',farsicom_source='Existing verified origin')
        plan=self.preview();self.assertEqual(plan['issues'],[]);self.assertEqual(plan['summary']['fill'],1)
        self.assertEqual(plan['rows'][0]['source_status'],'review');self.assertNotIn('farsicom_source',plan['plans']['001']['changes'])
        with self.enable():self.assertEqual(self.apply(plan['digest'])['profiles_filled'],1)
        patient.refresh_from_db();self.assertEqual(patient.farsicom_source,'Existing verified origin');self.assertEqual(patient.case_number,'CASE-1')
        self.m['profiles'][0]['row_sha256']='0'*64;self.assertTrue(self.preview()['issues'])
    def test_expired_review_token_and_oversize_selection(self):
        from django.core import signing
        from unittest.mock import patch
        from core.crm_profiles_only_admin import SALT
        self.client.force_login(self.owner)
        plan=self.preview()
        with patch('django.core.signing.time.time',return_value=1000):token=signing.dumps({'actor':self.owner.pk,'digest':plan['digest']},salt=SALT)
        with self.enable(),patch('django.core.signing.time.time',return_value=1901):
            r=self.client.post(self.url,self.payload(action='apply',confirm='approve-profile-only',review_token=token));self.assertEqual(r.status_code,400)
        self.m['profiles']=self.m['profiles']*6
        with self.assertRaises(ValueError):self.preview()
        self.assertEqual(PatientProfile.objects.count(),0)

    def test_unassignable_finance_customer_formula_stops_entire_batch(self):
        from io import BytesIO
        from zipfile import ZipFile
        from xml.etree import ElementTree as ET
        ns='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
        old=book(('CustomerId','کلینیک','ورودی سرنخ','مبلغ فیش پرداختی'),[('001','Synthetic branch','Source','100'),('001','Synthetic branch','Source','100'),('002','Synthetic branch','Other A','100'),('002','Synthetic branch','Other B','100'),('unknown','Synthetic branch','','100')])
        with ZipFile(BytesIO(old)) as z:sheet=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
        cell=sheet.find(f'.//{ns}c[@r="A6"]');ET.SubElement(cell,ns+'f').text='1+1'
        ignored=sheet.find(f'.//{ns}c[@r="D2"]');ET.SubElement(ignored,ns+'f').text='1+1'
        buf=BytesIO()
        with ZipFile(buf,'w') as z:z.writestr('xl/worksheets/sheet1.xml',ET.tostring(sheet))
        self.f=buf.getvalue();self.m['finance_sha256']=sha256(self.f).hexdigest()
        plan=self.preview();self.assertEqual(len(plan['issues']),1);self.assertEqual(plan['issues'][0]['row'],6)
        with self.enable():
            with self.assertRaises(ValueError):self.apply(plan['digest'])
        self.assertEqual(PatientProfile.objects.count(),0)
