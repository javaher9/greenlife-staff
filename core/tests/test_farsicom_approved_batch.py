from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
import os
from unittest.mock import patch
from django.contrib.auth.models import User,Group,Permission
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase,Client,override_settings
from django.urls import reverse
from django.utils import timezone
from core.tests.test_crm_batch_preview import book
from core.crm_batch_preview import read_rows,COLUMNS,FINANCE,REQUIRED
from core.farsicom_approved_batch import preview_batch,apply_batch,receipt_row_digest,allowed_actor
from core.crm_income_archive import reportable_income_rows,is_archived_income
from core.patient_receipt_totals import patient_receipt_totals,FIELDS
from core.models import PatientProfile,FinancialTransaction,Branch,ReferralLead,VisitAppointment,AuditLog,SmsScheduledMessage,SmsMessageLog

@override_settings(CRM_APPROVED_BATCH_APPLY_ENABLED=True,
                   CRM_APPROVED_BATCH_APPLY_USERNAMES="owner-batch-synthetic")
class ApprovedBatchTests(TestCase):
    def setUp(self):
        self.owner=User.objects.create_superuser('owner-batch-synthetic',password='unused')
        self.operator=User.objects.create_user('operator-batch-synthetic',password='unused',is_staff=True)
        self.branch=Branch.objects.create(name='Synthetic branch')
        self.p=book(COLUMNS,[('00001','Synthetic One','CASE-1','09120000401','')])
        self.rows=[('00001','Synthetic branch','NULL','2000000','کارتخوان','2026-12-21','NULL','Synthetic One','Synthetic Doctor','Synthetic Flower','Source'),
                   ('00001','Synthetic branch','NULL','3000000','کارت به کارت','2026-12-22','NULL','Synthetic One','','','Source')]
        self.f=book(FINANCE,self.rows)
        self.url=reverse('admin:core_farsicom_approved_batch')
    def manifest(self,*,p=None,f=None,selected=('00001',),home=None,mutate=None):
        p=p or self.p;f=f or self.f
        rows=read_rows(f,FINANCE,required_columns=('CustomerId','کلینیک',*REQUIRED))
        data={'schema':1,'profile_sha256':sha256(p).hexdigest(),'finance_sha256':sha256(f).hexdigest(),
            'amount_unit':'TOMAN','source_ids_authorized':True,'selected_customer_ids':list(selected),
            'profile_home_branches':home or {code:'Synthetic branch' for code in selected},
            'receipt_date_start':'2026-12-01','receipt_date_end':'2026-12-29',
            'receipts':[{'row':n,'row_sha256':receipt_row_digest(v),'external_id':f'glapi:fixture:{n}',
                'evidence_ref':f'SYNTH-REF-{n}','source_id_verified':True,'identity_reviewed':True,'method_reviewed':True,
                'duplicate_resolution':'not_duplicate'} for n,v,_ in rows if v['CustomerId'] in selected]}
        if mutate:mutate(data)
        return json.dumps(data).encode()
    def preview(self,p=None,f=None,m=None):
        p=p or self.p;f=f or self.f;m=m or self.manifest(p=p,f=f)
        return preview_batch(p,f,m)
    def apply(self,p=None,f=None,m=None,expected=None,actor=None,approved=True):
        p=p or self.p;f=f or self.f;m=m or self.manifest(p=p,f=f)
        expected=expected or self.preview(p,f,m)['digest']
        return apply_batch(p,f,m,actor=actor or self.owner,approved=approved,expected_digest=expected)
    def counts(self):
        return tuple(x.objects.count() for x in (PatientProfile,FinancialTransaction,ReferralLead,VisitAppointment,SmsScheduledMessage,SmsMessageLog,AuditLog))
    def test_preview_no_writes_and_exact_units(self):
        before=self.counts();r=self.preview();self.assertEqual(self.counts(),before)
        self.assertEqual(r['issues'],[])
        self.assertEqual(r['summary']['total_toman'],'5000000');self.assertEqual(r['summary']['source_selected_toman'],'5000000');self.assertEqual(r['summary']['held_toman'],'0')
        self.assertEqual(r['summary']['before_cutover_toman'],'2000000')
        self.assertEqual(r['summary']['archived_from_cutover_toman'],'3000000')
        self.assertEqual(r['summary']['profiles'],{'create':1})
    def test_apply_and_archive_idempotency_no_side_effects(self):
        with patch('core.sms_event_hooks.schedule_sms_event') as sms,patch('core.finance_attribution.sync_call_center_sale') as sales:
            out=self.apply();self.assertEqual(out['receipts_created'],2);self.assertEqual(out['archived_created_toman'],'3000000');self.assertEqual(out['historical_created_toman'],'2000000');sms.assert_not_called();sales.assert_not_called()
        p=PatientProfile.objects.get(crm_id='00001')
        self.assertEqual(p.farsicom_status,'won');self.assertEqual(p.home_branch,self.branch)
        receipts=FinancialTransaction.objects.order_by('occurred_at')
        self.assertEqual([x.amount for x in receipts],[Decimal('20000000'),Decimal('30000000')])
        self.assertEqual([x.payment_method for x in receipts],['POS','CC']);self.assertTrue(all(x.service=='' and x.sale_reason=='' for x in receipts));self.assertEqual(receipts[0].raw_data['پرداخت خدمات مرتبط'],'NULL')
        self.assertFalse(any(x.receipt_image or x.appointment_id or x.call_center_owner_id for x in receipts))
        self.assertEqual([x.raw_data['نحوه پرداخت فیش'] for x in receipts],['کارتخوان','کارت به کارت'])
        self.assertEqual(reportable_income_rows(receipts).count(),1)
        self.assertTrue(is_archived_income(receipts[1]))
        totals=patient_receipt_totals(receipts.values(*FIELDS))
        self.assertEqual(totals['approved'],Decimal('20000000'))
        self.assertEqual(totals['crm_archive_unmatched'],Decimal('30000000'))
        self.assertEqual(ReferralLead.objects.count(),0);self.assertEqual(VisitAppointment.objects.count(),0)
        self.assertEqual(SmsScheduledMessage.objects.count(),0);self.assertEqual(SmsMessageLog.objects.count(),0)
        before=self.counts();out=self.apply()
        self.assertEqual(out['receipts_created'],0);self.assertEqual(out['receipts_unchanged'],2);self.assertEqual(out['receipt_unchanged_toman'],'5000000');self.assertEqual(self.counts(),before)
    def test_bad_manifest_official_id_or_approval(self):
        for edit in (lambda m:m.update(source_ids_authorized=False),lambda m:m['receipts'][0].update(external_id='amount-hash'),
                     lambda m:m['receipts'][0].update(row_sha256='0'*64),lambda m:m.update(amount_unit='RIAL'),
                     lambda m:m['receipts'][0].update(source_id_verified=False)):
            with self.subTest(edit=edit):
                m=self.manifest(mutate=edit)
                try:r=self.preview(m=m)
                except ValueError:continue
                self.assertTrue(r['issues'])
        self.assertEqual(self.counts()[:2],(0,0))
    def test_dual_mobile_hard_block(self):
        p=book(COLUMNS,[('00001','Synthetic One','CASE-1','09120000401,09120000402','')]);m=self.manifest(p=p)
        self.assertTrue(self.preview(p=p,m=m)['issues'])
        with self.assertRaises(ValueError):self.apply(p=p,m=m)
        self.assertEqual(self.counts()[:2],(0,0))
    def test_unknown_branch_or_home_hold(self):
        m=self.manifest(home={'00001':'Missing'})
        self.assertTrue(self.preview(m=m)['issues'])
        f=book(FINANCE,[(*self.rows[0][:1],'Missing',*self.rows[0][2:])])
        self.assertTrue(self.preview(f=f)['issues'])
        self.assertFalse(Branch.objects.filter(name='Missing').exists())
    def test_identical_rows_need_verified_distinct_receipt_ids(self):
        f=book(FINANCE,[self.rows[0],self.rows[0]])
        self.assertTrue(self.preview(f=f)['issues'])
        def distinct(m):
            for r in m['receipts']:r['duplicate_resolution']='confirmed_distinct'
        m=self.manifest(f=f,mutate=distinct)
        self.assertEqual(self.preview(f=f,m=m)['issues'],[])
        self.assertEqual(self.apply(f=f,m=m)['receipts_created'],2)
    def test_same_id_cannot_be_distinct(self):
        f=book(FINANCE,[self.rows[0],self.rows[0]])
        def dup(m):
            m['receipts'][1]['external_id']=m['receipts'][0]['external_id']
            for r in m['receipts']:r['duplicate_resolution']='confirmed_distinct'
        with self.assertRaises(ValueError):self.preview(f=f,m=self.manifest(f=f,mutate=dup))
    def test_changed_source_or_manifest_digest_holds(self):
        m=self.manifest()
        plan=self.preview(m=m)
        changed=self.manifest(mutate=lambda x:x['receipts'][0].update(evidence_ref='CHANGED'))
        with self.assertRaises(ValueError):self.apply(m=changed,expected=plan['digest'])
        with self.assertRaises(ValueError):self.apply(f=book(FINANCE,[self.rows[0]]),m=m)
        self.assertEqual(self.counts()[:2],(0,0))
    def test_owner_explicit_required(self):
        with self.assertRaises(PermissionDenied):self.apply(actor=self.operator)
        with self.assertRaises(PermissionDenied):self.apply(approved=False)
        self.assertEqual(self.counts()[:2],(0,0))
    def test_existing_manual_possible_duplicate_hold(self):
        FinancialTransaction.objects.create(source='manual',branch=self.branch,patient_ref='00001',
            person_name='Synthetic One',occurred_at=timezone.make_aware(__import__('datetime').datetime(2026,12,22)),
            amount=Decimal('30000000'),payment_method='CC S',entry_type='inc',review_status='approved')
        self.assertTrue(self.preview()['issues'])
        with self.assertRaises(ValueError):self.apply()
        self.assertEqual(FinancialTransaction.objects.count(),1)
        self.assertEqual(PatientProfile.objects.count(),0)
    def test_existing_wrong_unit_exact_id_hold(self):
        FinancialTransaction.objects.create(source='crm',external_id='glapi:fixture:2',branch=self.branch,patient_ref='00001',
            person_name='Synthetic One',occurred_at=timezone.make_aware(__import__('datetime').datetime(2026,12,21)),
            amount=Decimal('2000000'),payment_method='POS',entry_type='inc',review_status='approved')
        self.assertTrue(self.preview()['issues'])
        self.assertEqual(FinancialTransaction.objects.count(),1)
    def test_conflicting_existing_patient_hold(self):
        PatientProfile.objects.create(full_name='Synthetic One',phone='09120000409',crm_id='00001',case_number='CASE-1')
        self.assertTrue(self.preview()['issues'])
    def test_no_future_or_outside_approved_window(self):
        m=self.manifest(mutate=lambda x:x.update(receipt_date_start='2026-12-22'))
        self.assertTrue(self.preview(m=m)['issues'])
    @override_settings(CRM_INCOME_ARCHIVE_ENABLED=False)
    def test_postcutover_archive_disabled_block(self):
        self.assertTrue(any('آرشیو' in i['reason'] for i in self.preview()['issues']))
        with self.assertRaises(ValueError):self.apply()
    def test_all_selected_rows_required(self):
        m=self.manifest(mutate=lambda x:x['receipts'].pop())
        self.assertTrue(self.preview(m=m)['issues'])
    def test_finance_only_code_not_auto_lead(self):
        f=book(FINANCE,[('00002',*self.rows[0][1:])]);m=self.manifest(f=f,selected=('00002',))
        self.assertTrue(self.preview(f=f,m=m)['issues']);self.assertEqual(ReferralLead.objects.count(),0)
    def payload(self,action='preview',**kwargs):
        return {**{'action':action,'profiles':SimpleUploadedFile('profiles.xlsx',self.p),'finance':SimpleUploadedFile('finance.xlsx',self.f),
            'manifest':SimpleUploadedFile('manifest.json',self.manifest())},**kwargs}
    def test_admin_route_owner_preview_then_apply(self):
        self.client.force_login(self.operator)
        self.operator.groups.add(Group.objects.create(name='crm_import_preview'))
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.client.force_login(self.owner)
        pre=self.counts();r=self.client.post(self.url,self.payload())
        self.assertEqual(r.status_code,200);self.assertEqual(self.counts()[:6],pre[:6]);self.assertFalse(AuditLog.objects.filter(action__in=('farsicom_batch_profile','farsicom_batch_receipt')).exists())
        token=r.context['review_token'];self.assertTrue(token)
        self.assertEqual(self.client.post(self.url,self.payload('apply',review_token=token)).status_code,403)
        r=self.client.post(self.url,self.payload('apply',review_token=token,confirm='approve-exact-batch'))
        self.assertEqual(r.status_code,200);self.assertEqual(r.context['applied']['receipts_created'],2)
        r=self.client.post(self.url,self.payload('apply',review_token=token,confirm='approve-exact-batch'))
        self.assertEqual(r.status_code,400);self.assertEqual(FinancialTransaction.objects.count(),2)
    def test_admin_csrf_blocks_write(self):
        csrf=Client(enforce_csrf_checks=True);csrf.force_login(self.owner)
        pre=self.counts();r=csrf.post(self.url,self.payload())
        # Staff middleware may redirect rejected authenticated writes to safe GET.
        self.assertIn(r.status_code,(302,403));self.assertEqual(self.counts()[:6],pre[:6]);self.assertFalse(AuditLog.objects.filter(action__in=('farsicom_batch_profile','farsicom_batch_receipt')).exists())

    @override_settings(CRM_APPROVED_BATCH_APPLY_ENABLED=False)
    def test_feature_disabled_by_default_preview_only(self):
        plan=self.preview();self.assertEqual(plan['issues'],[])
        with self.assertRaises(PermissionDenied):self.apply()
        self.client.force_login(self.owner);r=self.client.post(self.url,self.payload())
        self.assertEqual(r.status_code,200);self.assertIsNone(r.context.get('review_token'))
        self.assertEqual(self.counts()[:2],(0,0))

    def test_manifest_draft_readonly_no_generated_receipt_ids(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from django.core.management import call_command
        from io import StringIO
        before=self.counts()
        with TemporaryDirectory() as td:
            p=Path(td)/'p.xlsx';f=Path(td)/'f.xlsx';m=Path(td)/'draft.json'
            p.write_bytes(self.p);f.write_bytes(self.f)
            call_command('farsicom_manifest_draft',profiles=str(p),finance=str(f),output=str(m),stdout=StringIO())
            data=json.loads(m.read_bytes())
            self.assertFalse(data['source_ids_authorized']);self.assertEqual(data['selected_customer_ids'],[])
            self.assertEqual(len(data['receipts']),2)
            self.assertTrue(all(not r['external_id'] and not r['source_id_verified'] for r in data['receipts']))
            with self.assertRaises(ValueError):self.preview(m=m.read_bytes())
        self.assertEqual(self.counts(),before)

    def test_explicit_known_service_mapping_and_unknown_hold(self):
        good=list(self.rows[0]);good[6]='پکیج دستگاه'
        f=book(FINANCE,[tuple(good)]);self.assertEqual(self.preview(f=f)['issues'],[])
        self.apply(f=f);self.assertEqual(FinancialTransaction.objects.get().sale_reason,'device_package')
        bad=list(self.rows[1]);bad[6]='unknown service'
        self.assertTrue(self.preview(f=book(FINANCE,[tuple(bad)]))['issues'])

    def test_owner_allowlist_denies_other_superuser_even_enabled(self):
        other=User.objects.create_superuser('other-superuser-synthetic',password='unused')
        self.assertTrue(allowed_actor(self.owner))
        self.assertFalse(allowed_actor(other))
        with self.assertRaises(PermissionDenied):self.apply(actor=other)
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.assertEqual(self.counts()[:2],(0,0))

    @override_settings(CRM_APPROVED_BATCH_APPLY_USERNAMES='')
    def test_empty_allowlist_denies_owner_even_enabled(self):
        self.assertFalse(allowed_actor(self.owner))
        with self.assertRaises(PermissionDenied):self.apply()
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url).status_code,403)

    @override_settings(CRM_APPROVED_BATCH_APPLY_USERNAMES='operator-batch-synthetic')
    def test_allowlisted_staff_requires_explicit_permissions(self):
        self.assertFalse(allowed_actor(self.operator))
        for codename in ('add_patientprofile','change_patientprofile','add_financialtransaction'):
            self.operator.user_permissions.add(Permission.objects.get(content_type__app_label='core',codename=codename))
        actor=User.objects.get(pk=self.operator.pk)
        self.assertTrue(allowed_actor(actor))
        actor.is_staff=False
        self.assertFalse(allowed_actor(actor))
        actor.is_staff=True
        actor.is_active=False
        self.assertFalse(allowed_actor(actor))

    def test_environment_allowlist_exact_names_and_impersonation_denied(self):
        with override_settings():
            del __import__('django.conf',fromlist=['settings']).settings.CRM_APPROVED_BATCH_APPLY_USERNAMES
            with patch.dict(os.environ,{'CRM_APPROVED_BATCH_APPLY_USERNAMES':'other, owner-batch-synthetic '}):
                self.assertTrue(allowed_actor(self.owner))
            with patch.dict(os.environ,{'CRM_APPROVED_BATCH_APPLY_USERNAMES':'OWNER-BATCH-SYNTHETIC'}):
                self.assertFalse(allowed_actor(self.owner))
            with patch.dict(os.environ,{'CRM_APPROVED_BATCH_APPLY_USERNAMES':''}):
                self.assertFalse(allowed_actor(self.owner))
        self.client.force_login(self.owner)
        session=self.client.session
        session['impersonator_user_id']=self.operator.pk
        session.save()
        self.assertEqual(self.client.get(self.url).status_code,403)
