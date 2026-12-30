from hashlib import sha256
from decimal import Decimal
from django.test import TestCase,SimpleTestCase,override_settings
from django.contrib.auth.models import User,Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from core.tests.test_crm_batch_preview import book
from core.tests.test_farsicom_approved_batch import ApprovedBatchTests
from core.crm_batch_preview import COLUMNS,FINANCE,build_preview,review_summary_csv
from core.crm_scoped_payment_mapping import approved_pair,resolve_historical_method,manifest_rule,RULE,COMBINED_RULE
from core.finance_payment_methods import canonical_payment_method
from core.crm_income_archive import reportable_income_rows
from core.models import FinancialTransaction,PatientProfile,AuditLog,Branch

class ScopedResolverTests(SimpleTestCase):
    def test_exact_persian_token_only_no_global_alias(self):
        mapping={'rule':RULE}
        for raw in ('کارتخوان','کارت خوان','كارت‌خوان'):
            self.assertEqual(resolve_historical_method(raw,mapping),('Pos S',True))
            self.assertEqual(canonical_payment_method(raw),'POS')
            self.assertEqual(resolve_historical_method(raw),('POS',False))
        for raw in ('POS','پوز','POS-H','کارتخوان H','کارتخوان S','کارتخوان-'):
            self.assertFalse(resolve_historical_method(raw,mapping)[1])
    def test_default_and_malformed_config_off(self):
        for config in ('','bad-hash','a'*64+':'+ 'b'*64+',invalid'):
            with override_settings(CRM_HISTORICAL_POS_S_SHA_PAIRS=config):
                self.assertIsNone(approved_pair(b'example1',b'example2'))
    def test_pair_exact_and_manifest_opt_in(self):
        a,b=b'file-a',b'file-b';pair=sha256(a).hexdigest()+':'+sha256(b).hexdigest()
        with override_settings(CRM_HISTORICAL_POS_S_SHA_PAIRS=pair):
            rule=approved_pair(a,b);self.assertIsNotNone(rule);self.assertIsNone(approved_pair(a,b+'x'.encode()))
            with self.assertRaises(ValueError):manifest_rule({},a,b)
            provided={**rule,'owner_approved':True,'evidence_ref':'SYNTH-OWNER-APPROVAL'}
            self.assertEqual(manifest_rule({'historical_payment_mapping':provided},a,b),provided)
            for k,v in [('target_code','Pos H'),('owner_approved',False),('finance_sha256','0'*64),('evidence_ref','')]:
                with self.assertRaises(ValueError):manifest_rule({'historical_payment_mapping':{**provided,k:v}},a,b)
            with self.assertRaises(ValueError):manifest_rule({'historical_payment_mapping':provided},a,b'other')

@override_settings(CRM_APPROVED_BATCH_APPLY_ENABLED=True,CRM_APPROVED_BATCH_APPLY_USERNAMES='owner-batch-synthetic')
class ScopedApprovedBatchTests(TestCase):
    # Reuse only source fixture construction/helpers, not its unrelated tests.
    setUp=ApprovedBatchTests.setUp
    manifest=ApprovedBatchTests.manifest
    preview=ApprovedBatchTests.preview
    apply=ApprovedBatchTests.apply
    counts=ApprovedBatchTests.counts
    def mapped_fixture(self):
        # Both rows are generic Persian source methods; one is archived from Dey.
        rows=[self.rows[0],(*self.rows[1][:4],'کارت خوان',*self.rows[1][5:])]
        f=book(FINANCE,rows)
        pair=sha256(self.p).hexdigest()+':'+sha256(f).hexdigest()
        return f,pair
    def test_scoped_preview_and_apply_raw_and_archive(self):
        f,pair=self.mapped_fixture()
        with override_settings(CRM_HISTORICAL_POS_S_SHA_PAIRS=pair):
            rule=approved_pair(self.p,f)
            m=self.manifest(f=f,mutate=lambda data:data.update(historical_payment_mapping={**rule,'owner_approved':True,'evidence_ref':'SYNTH-OWNER-APPROVAL'}))
            legacy=build_preview(self.p,f);self.assertTrue(legacy['scoped_pos_s_mapping']);self.assertEqual(legacy['scoped_pos_s_rows'],2)
            with self.assertRaises(ValueError):self.preview(f=f)
            plan=self.preview(f=f,m=m);self.assertEqual(plan['issues'],[]);self.assertEqual(plan['summary']['scoped_pos_s_rows'],2)
            self.assertEqual([r['method'] for r in plan['receipts']],['Pos S','Pos S'])
            with override_settings(CRM_APPROVED_BATCH_APPLY_ENABLED=False):
                with self.assertRaises(PermissionDenied):self.apply(f=f,m=m,expected=plan['digest'])
            result=self.apply(f=f,m=m,expected=plan['digest']);self.assertEqual(result['receipts_created'],2)
            receipts=list(FinancialTransaction.objects.order_by('occurred_at'))
            self.assertEqual([r.payment_method for r in receipts],['Pos S','Pos S'])
            self.assertEqual([r.raw_data['نحوه پرداخت فیش'] for r in receipts],['کارتخوان','کارت خوان'])
            for r in receipts:self.assertEqual(r.raw_data['migration_payment_method_mapping']['evidence_ref'],'SYNTH-OWNER-APPROVAL');self.assertEqual(r.source,'crm')
            self.assertEqual(reportable_income_rows(FinancialTransaction.objects.all()).count(),1)
            self.assertEqual(reportable_income_rows(FinancialTransaction.objects.filter(occurred_at__date='2026-12-22')).count(),0)
            self.assertEqual(AuditLog.objects.filter(action='farsicom_batch_receipt',metadata__historical_payment_mapping_rule=rule['rule']).count(),2)
            self.assertEqual(self.apply(f=f,m=m)['receipts_created'],0)
    def test_mapping_revocation_and_stale_digest_fail_no_write(self):
        f,pair=self.mapped_fixture()
        with override_settings(CRM_HISTORICAL_POS_S_SHA_PAIRS=pair):
            rule=approved_pair(self.p,f);m=self.manifest(f=f,mutate=lambda d:d.update(historical_payment_mapping={**rule,'owner_approved':True,'evidence_ref':'SYNTH-OWNER'}));plan=self.preview(f=f,m=m)
        with override_settings(CRM_HISTORICAL_POS_S_SHA_PAIRS=''):
            with self.assertRaises(ValueError):self.apply(f=f,m=m,expected=plan['digest'])
        self.assertEqual(FinancialTransaction.objects.count(),0);self.assertEqual(PatientProfile.objects.count(),0)

class ReviewDownloadTests(TestCase):
    def setUp(self):
        self.owner=User.objects.create_superuser('summary-owner-synthetic',password='unused')
        self.operator=User.objects.create_user('summary-denied-synthetic',is_staff=True,password='unused')
        self.branch=Branch.objects.create(name='Synthetic branch')
        self.p=book(COLUMNS,[('SYNTHCODE1','SYNTHETIC PRIVATE NAME','SYNTHCASE1','09120000401','')])
        self.f=book(FINANCE,[('SYNTHCODE1','Synthetic branch','NULL','987654321','کارتخوان','2026-12-22','NULL','SYNTHETIC PRIVATE NAME','Synthetic Doctor','Synthetic Flower','Source')])
        self.url=reverse('admin:core_farsicom_batch_preview')
    def payload(self,action):return {'action':action,'profiles':SimpleUploadedFile('synthetic-profiles.xlsx',self.p),'finance':SimpleUploadedFile('synthetic-finance.xlsx',self.f)}
    def test_download_redacted_read_only_existing_permission(self):
        self.client.force_login(self.owner);before=set(AuditLog.objects.values_list('pk',flat=True));r=self.client.post(self.url,self.payload('summary'))
        self.assertEqual(r.status_code,200);self.assertIn('text/csv',r['Content-Type']);self.assertIn('no-store',r['Cache-Control']);self.assertIn('private',r['Cache-Control'])
        body=r.content.decode('utf-8-sig');self.assertIn('شماره سطر فایل',body);self.assertIn('مشتری,2,قابل ایجاد',body)
        for sensitive in ('SYNTHCODE1','SYNTHCASE1','SYNTHETIC PRIVATE NAME','09120000401','987654321','synthetic-profiles.xlsx','2026-12-22'):
            self.assertNotIn(sensitive,body)
        self.assertEqual(PatientProfile.objects.count(),0);self.assertEqual(FinancialTransaction.objects.count(),0);new=AuditLog.objects.exclude(pk__in=before);self.assertFalse(new.exclude(action='write').exists());self.assertTrue(all(a.metadata.get('payload')=={} for a in new.filter(path=self.url)))
        self.client.force_login(self.operator);self.assertEqual(self.client.post(self.url,self.payload('summary')).status_code,403)
        self.operator.groups.add(Group.objects.create(name='crm_import_preview'));self.assertEqual(self.client.post(self.url,self.payload('summary')).status_code,200)
        self.assertEqual(self.client.post(self.url,self.payload('apply')).status_code,400)
    def test_mapped_preview_label_only_exact_pair(self):
        self.client.force_login(self.owner);pair=sha256(self.p).hexdigest()+':'+sha256(self.f).hexdigest()
        with override_settings(CRM_HISTORICAL_POS_S_SHA_PAIRS=pair):
            r=self.client.post(self.url,self.payload('preview'));self.assertContains(r,'نگاشت تاریخی تأییدشده فقط برای همین دو فایل')
        with override_settings(CRM_HISTORICAL_POS_S_SHA_PAIRS=''):
            r=self.client.post(self.url,self.payload('preview'));self.assertNotContains(r,'نگاشت تاریخی تأییدشده فقط برای همین دو فایل')

class DualScopedResolverTests(SimpleTestCase):
    def test_explicit_dual_scope_exact_tokens_and_manifest(self):
        a,b=b'synthetic-profile',b'synthetic-finance';pair=sha256(a).hexdigest()+':'+sha256(b).hexdigest()
        with override_settings(CRM_HISTORICAL_POS_S_SHA_PAIRS=pair,CRM_HISTORICAL_CC_G_SHA_PAIRS=pair):
            rule=approved_pair(a,b);self.assertEqual(rule['rule'],COMBINED_RULE)
            self.assertEqual(len(rule['mappings']),2)
            for raw in ('کارت به کارت','كارت‌به‌كارت','کارتبهکارت'):
                self.assertEqual(resolve_historical_method(raw,rule),('CC G',True));self.assertEqual(canonical_payment_method(raw),'CC')
            for raw in ('CC','card to card','کارت به کارت G','کارت به کارت / حواله','کارت به کارت-'):
                self.assertFalse(resolve_historical_method(raw,rule)[1])
            self.assertEqual(resolve_historical_method('کارتخوان',rule),('Pos S',True))
            self.assertIsNone(approved_pair(a,b+b'changed'))
            provided={**rule,'owner_approved':True,'evidence_ref':'SYNTH-DUAL'}
            self.assertEqual(manifest_rule({'historical_payment_mapping':provided},a,b),provided)
            for bad in ({**provided,'mappings':rule['mappings'][:1]},{**provided,'owner_approved':False},{**provided,'mappings':[rule['mappings'][0],{'source_token':'کارت به کارت','target_code':'CC P'}]}):
                with self.assertRaises(ValueError):manifest_rule({'historical_payment_mapping':bad},a,b)
        with override_settings(CRM_HISTORICAL_POS_S_SHA_PAIRS=pair,CRM_HISTORICAL_CC_G_SHA_PAIRS=''):
            old=approved_pair(a,b);self.assertEqual(old['rule'],RULE);self.assertEqual(resolve_historical_method('کارت به کارت',old),('CC',False))
        for pos,cc in (('',pair),(pair,'bad-hash'),('','')):
            with override_settings(CRM_HISTORICAL_POS_S_SHA_PAIRS=pos,CRM_HISTORICAL_CC_G_SHA_PAIRS=cc):self.assertIsNone(approved_pair(a,b))

@override_settings(CRM_APPROVED_BATCH_APPLY_ENABLED=True,CRM_APPROVED_BATCH_APPLY_USERNAMES='owner-batch-synthetic')
class DualScopedApprovedBatchTests(TestCase):
    setUp=ApprovedBatchTests.setUp
    manifest=ApprovedBatchTests.manifest
    preview=ApprovedBatchTests.preview
    apply=ApprovedBatchTests.apply
    def test_dual_preview_receipts_raw_archive_and_revocation(self):
        pair=sha256(self.p).hexdigest()+':'+sha256(self.f).hexdigest()
        with override_settings(CRM_HISTORICAL_POS_S_SHA_PAIRS=pair,CRM_HISTORICAL_CC_G_SHA_PAIRS=pair):
            rule=approved_pair(self.p,self.f);m=self.manifest(mutate=lambda d:d.update(historical_payment_mapping={**rule,'owner_approved':True,'evidence_ref':'SYNTH-DUAL'}))
            read=build_preview(self.p,self.f);self.assertEqual((read['scoped_pos_s_rows'],read['scoped_cc_g_rows']),(1,1))
            plan=self.preview(m=m);self.assertEqual(plan['issues'],[]);self.assertEqual([x['method'] for x in plan['receipts']],['Pos S','CC G'])
            self.assertEqual((plan['summary']['scoped_pos_s_rows'],plan['summary']['scoped_cc_g_rows']),(1,1))
            with override_settings(CRM_HISTORICAL_CC_G_SHA_PAIRS=''):
                with self.assertRaises(ValueError):self.apply(m=m,expected=plan['digest'])
            self.assertEqual(FinancialTransaction.objects.count(),0)
            self.assertEqual(self.apply(m=m,expected=plan['digest'])['receipts_created'],2)
            rows=list(FinancialTransaction.objects.order_by('occurred_at'))
            self.assertEqual([x.payment_method for x in rows],['Pos S','CC G']);self.assertEqual([x.raw_data['نحوه پرداخت فیش'] for x in rows],['کارتخوان','کارت به کارت'])
            for x in rows:
                self.assertEqual(x.source,'crm');self.assertEqual(x.raw_data['migration_payment_method_applied'],x.payment_method);self.assertEqual(x.raw_data['migration_payment_method_mapping']['evidence_ref'],'SYNTH-DUAL')
            self.assertEqual(reportable_income_rows(FinancialTransaction.objects.filter(occurred_at__date='2026-12-22')).count(),0)
            self.assertEqual(self.apply(m=m)['receipts_created'],0)
