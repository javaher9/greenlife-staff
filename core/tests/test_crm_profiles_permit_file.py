"""Synthetic-only private permit-file route, no production data or token."""
from hashlib import sha256
from unittest.mock import patch
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase,Client,override_settings
from django.views.decorators.debug import sensitive_variables
from core.crm_profiles_permits import mint_permit,PERMIT_ACTION
from core.models import PatientProfile,FinancialTransaction,AuditLog
from core.tests.test_crm_profiles_only import ProfilesOnlyTests as Fixtures

@override_settings(CRM_APPROVED_BATCH_APPLY_USERNAMES='',CRM_APPROVED_BATCH_APPLY_ENABLED=False,
    CRM_PROFILES_ONLY_USERNAMES='',CRM_PROFILES_ONLY_APPLY_ENABLED=False,CRM_PROFILES_ONLY_APPROVED_MANIFEST_SHA256='')
class PermitFileTests(TestCase):
    setUp=Fixtures.setUp
    raw=Fixtures.raw
    payload=Fixtures.payload
    counts=Fixtures.counts
    def mint(self):return mint_permit(self.owner,{'manifest_sha256':sha256(self.raw()).hexdigest(),'profile_sha256':sha256(self.p).hexdigest(),'finance_sha256':sha256(self.f).hexdigest(),'approval_ref':self.m['approval_ref']})
    def file(self,value):return SimpleUploadedFile('synthetic-permit.txt',value if isinstance(value,bytes) else value.encode('ascii'),content_type='text/plain')
    def post(self,value,**kw):return self.client.post(self.url+'?permit=1',self.payload(owner_permit_file=self.file(value),**kw))
    def test_file_preview_apply_must_reattach_no_echo_no_extra_writes(self):
        self.client.force_login(self.owner);token=self.mint();before=self.counts()
        r=self.post(token,action='preview',owner_permit='');self.assertEqual(r.status_code,200);self.assertEqual(r.context['summary']['create'],2)
        self.assertNotContains(r,token);self.assertNotIn('owner_permit',r.context);self.assertIn('no-store',r['Cache-Control']);self.assertContains(r,'owner_permit_file')
        signed=r.context['review_token'];self.assertEqual(self.client.post(self.url+'?permit=1',self.payload(action='apply',owner_permit='',confirm='approve-profile-only',review_token=signed)).status_code,403)
        r=self.post(token,action='apply',owner_permit='',confirm='approve-profile-only',review_token=signed);self.assertEqual(r.status_code,200);self.assertNotContains(r,token);self.assertEqual(r.context['applied']['profiles_created'],2)
        self.assertEqual(self.counts(),before);self.assertEqual(FinancialTransaction.objects.count(),0);self.assertEqual(AuditLog.objects.filter(action=PERMIT_ACTION).count(),1)
        self.assertEqual(self.post(token,action='preview').status_code,403);self.assertFalse(any(token in str(x) for x in AuditLog.objects.values_list('metadata',flat=True)))
    def test_invalid_empty_oversize_whitespace_nonascii_and_multiple_conflict(self):
        self.client.force_login(self.owner);token=self.mint();raw=token.encode('ascii')
        for bad in (b'',b'a'*4097,raw+b'\n',b' '+raw,b'\xef\xbb\xbf'+raw,b'\xff',raw+b'\x00'):
            with self.subTest(length=len(bad)):self.assertEqual(self.post(bad,action='preview').status_code,403)
        self.assertEqual(self.post(token,action='preview',owner_permit=token).status_code,403)
        self.assertEqual(self.post(token,action='preview',owner_permit=['','']).status_code,403)
        self.assertEqual(self.client.post(self.url+'?permit=1',self.payload(action='preview',owner_permit=token,owner_permit_file='unexpected-text')).status_code,403)
        r=self.client.post(self.url+'?permit=1',self.payload(action='preview',owner_permit_file=[self.file(token),self.file(token)]));self.assertEqual(r.status_code,403)
        self.assertEqual(PatientProfile.objects.count(),0);self.assertEqual(AuditLog.objects.filter(action=PERMIT_ACTION).count(),0)
    def test_text_compatibility_also_no_echo_wrong_actor_expired_csrf(self):
        self.client.force_login(self.owner);token=self.mint();r=self.client.post(self.url+'?permit=1',self.payload(action='preview',owner_permit=token));self.assertEqual(r.status_code,200);self.assertNotContains(r,token)
        self.client.force_login(self.other);self.assertEqual(self.post(token,action='preview').status_code,403)
        self.client.force_login(self.owner)
        with patch('django.core.signing.time.time',return_value=1000):old=self.mint()
        with patch('django.core.signing.time.time',return_value=1901):self.assertEqual(self.post(old,action='preview').status_code,403)
        c=Client(enforce_csrf_checks=True);c.force_login(self.owner);self.assertEqual(c.get(self.url+'?permit=1').status_code,200)
        blocked=c.post(self.url+'?permit=1',self.payload(action='preview',owner_permit_file=self.file(token)));self.assertEqual(blocked.status_code,302)
        self.assertEqual(PatientProfile.objects.count(),0);self.assertEqual(AuditLog.objects.filter(action=PERMIT_ACTION).count(),0)

    @sensitive_variables('token','report','plan')
    @override_settings(DEBUG=False)
    def test_exception_report_masks_raw_permit_through_transaction_and_decoder(self):
        import sys
        from django.views.debug import ExceptionReporter
        from core.crm_profiles_only import apply_profiles,preview_profiles
        from core.crm_profiles_permits import decode_permit
        token=self.mint();plan=preview_profiles(self.p,self.f,self.raw())
        for kind in ('decode','apply'):
            try:
                if kind=='decode':
                    with patch('core.crm_profiles_permits.signing.loads',side_effect=RuntimeError('synthetic decoder error')):decode_permit(token,self.owner)
                else:
                    with patch.object(PatientProfile.objects,'create',side_effect=RuntimeError('synthetic transactional error')):
                        apply_profiles(self.p,self.f,self.raw(),actor=self.owner,approved=True,expected_digest=plan['digest'],owner_permit=token)
            except RuntimeError:
                report=ExceptionReporter(None,*sys.exc_info()).get_traceback_text()
                self.assertNotIn(token,report)
            else:self.fail('expected synthetic exception')
        self.assertEqual(PatientProfile.objects.count(),0);self.assertEqual(AuditLog.objects.filter(action=PERMIT_ACTION).count(),0)
