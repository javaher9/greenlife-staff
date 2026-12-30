"""Synthetic-only exact owner permit tests. No production source records."""
import io,json
from hashlib import sha256
from unittest.mock import patch
from django.contrib.auth.models import User
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.management import call_command,CommandError
from django.test import TestCase,Client,override_settings
from core.crm_profiles_only import apply_profiles,preview_profiles
from core.crm_profiles_permits import mint_permit,decode_permit,PERMIT_SALT,PERMIT_ACTION
from core.models import PatientProfile,AuditLog
from core.tests.test_crm_profiles_only import ProfilesOnlyTests as Fixtures

@override_settings(CRM_APPROVED_BATCH_APPLY_USERNAMES='',CRM_APPROVED_BATCH_APPLY_ENABLED=False,
    CRM_PROFILES_ONLY_USERNAMES='',CRM_PROFILES_ONLY_APPLY_ENABLED=False,CRM_PROFILES_ONLY_APPROVED_MANIFEST_SHA256='')
class ProfilesPermitTests(TestCase):
    setUp=Fixtures.setUp
    raw=Fixtures.raw
    payload=Fixtures.payload
    counts=Fixtures.counts
    def facts(self):return {'manifest_sha256':sha256(self.raw()).hexdigest(),'profile_sha256':sha256(self.p).hexdigest(),'finance_sha256':sha256(self.f).hexdigest(),'approval_ref':self.m['approval_ref']}
    def permit(self,actor=None):return mint_permit(actor or self.owner,self.facts())
    def post(self,**kw):return self.client.post(self.url+'?permit=1',self.payload(**kw))
    def preview(self,permit):return self.post(action='preview',owner_permit=permit)
    def test_exact_route_without_env_and_single_use_no_other_writes(self):
        self.client.force_login(self.owner);counts=self.counts();permit=self.permit()
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.assertEqual(self.client.get(self.url+'?permit=1').status_code,200)
        self.assertEqual(self.post(action='preview',owner_permit='').status_code,403)
        r=self.preview(permit);self.assertEqual(r.status_code,200);self.assertEqual(r.context['summary']['create'],2)
        token=r.context['review_token'];self.assertTrue(token)
        r=self.post(action='apply',owner_permit=permit,review_token=token,confirm='approve-profile-only')
        self.assertEqual(r.status_code,200);self.assertEqual(r.context['applied']['profiles_created'],2)
        self.assertEqual(PatientProfile.objects.count(),2);self.assertEqual(self.counts(),counts)
        self.assertEqual(AuditLog.objects.filter(action=PERMIT_ACTION).count(),1)
        self.assertEqual(AuditLog.objects.filter(action='farsicom_profiles_only').count(),2)
        self.assertEqual(PatientProfile.objects.get(crm_id='001').farsicom_source,' Exact source ')
        self.assertEqual(self.post(action='apply',owner_permit=permit,review_token=token,confirm='approve-profile-only').status_code,403)
        self.assertEqual(self.preview(permit).status_code,403)
        self.assertEqual(AuditLog.objects.filter(action=PERMIT_ACTION).count(),1)
        self.assertEqual(PatientProfile.objects.count(),2)
        self.assertFalse(any('owner_permit' in str(m) for m in AuditLog.objects.values_list('metadata',flat=True)))
    def test_actor_binding_and_impersonation(self):
        permit=self.permit();self.client.force_login(self.other)
        self.assertEqual(self.preview(permit).status_code,403)
        inactive=User.objects.create_user('inactive-synthetic',is_staff=True,is_active=False)
        with self.assertRaises(PermissionDenied):self.permit(inactive)
        limited=User.objects.create_user('limited-synthetic',is_staff=True)
        with self.assertRaises(PermissionDenied):self.permit(limited)
        self.client.force_login(limited);self.assertEqual(self.client.get(self.url+'?permit=1').status_code,403)
        self.client.force_login(self.owner);session=self.client.session;session['impersonator_user_id']=self.other.pk;session.save()
        self.assertEqual(self.preview(permit).status_code,403)
        self.assertEqual(PatientProfile.objects.count(),0)
    def test_tampering_pair_reference_expiry_and_financial_gate(self):
        self.client.force_login(self.owner);permit=self.permit()
        self.assertEqual(self.preview(permit+'x').status_code,403)
        self.m['approval_ref']='DIFFERENT-SYNTH';self.assertEqual(self.preview(permit).status_code,403)
        self.m['approval_ref']='SYNTH-REFERENCE'
        self.f+=b'changed';self.assertEqual(self.preview(permit).status_code,403);self.f=self.f[:-7]
        with patch('django.core.signing.time.time',return_value=1000):old=self.permit()
        with patch('django.core.signing.time.time',return_value=1901):self.assertEqual(self.preview(old).status_code,403)
        with override_settings(CRM_APPROVED_BATCH_APPLY_ENABLED=True):
            with self.assertRaises(PermissionDenied):self.permit()
            self.assertEqual(self.preview(permit).status_code,403)
        self.assertEqual(PatientProfile.objects.count(),0)
    def test_cross_permit_review_token_and_stale_preview(self):
        self.client.force_login(self.owner);a=self.permit();b=self.permit()
        token=self.preview(a).context['review_token']
        self.assertEqual(self.post(action='apply',owner_permit=b,review_token=token,confirm='approve-profile-only').status_code,403)
        self.assertEqual(self.post(action='apply',owner_permit=a,review_token=token).status_code,403)
        PatientProfile.objects.create(full_name='Synthetic mismatch',phone='09120000701',crm_id='different')
        self.assertEqual(self.post(action='apply',owner_permit=a,review_token=token,confirm='approve-profile-only').status_code,400)
        self.assertEqual(AuditLog.objects.filter(action=PERMIT_ACTION).count(),0)
        self.assertEqual(PatientProfile.objects.count(),1)
    def test_fresh_permission_recheck_and_transaction_rollback(self):
        permit=self.permit();plan=preview_profiles(self.p,self.f,self.raw())
        User.objects.filter(pk=self.owner.pk).update(is_active=False)
        with self.assertRaises(PermissionDenied):apply_profiles(self.p,self.f,self.raw(),actor=self.owner,approved=True,expected_digest=plan['digest'],owner_permit=permit)
        User.objects.filter(pk=self.owner.pk).update(is_active=True)
        orig=PatientProfile.objects.create
        def fail_second(**kwargs):
            if kwargs.get('crm_id')=='002':raise RuntimeError('synthetic rollback')
            return orig(**kwargs)
        with patch.object(PatientProfile.objects,'create',side_effect=fail_second),self.assertRaises(RuntimeError):
            apply_profiles(self.p,self.f,self.raw(),actor=self.owner,approved=True,expected_digest=plan['digest'],owner_permit=permit)
        self.assertEqual(PatientProfile.objects.count(),0);self.assertEqual(AuditLog.objects.filter(action=PERMIT_ACTION).count(),0)
        self.assertEqual(AuditLog.objects.filter(action='farsicom_profiles_only').count(),0)
    def test_real_csrf_guard(self):
        c=Client(enforce_csrf_checks=True);c.force_login(self.owner);permit=self.permit();url=self.url+'?permit=1'
        c.get(url)
        # Staff production CSRF recovery returns a safe GET redirect, not a
        # 403. The unsafe request still never reaches preview/apply.
        bad=c.post(url,self.payload(action='preview',owner_permit=permit));self.assertEqual(bad.status_code,302)
        self.assertEqual(bad['Location'],self.url);self.assertEqual(PatientProfile.objects.count(),0)
        name='csrftoken';token=c.cookies[name].value
        r=c.post(url,self.payload(action='preview',owner_permit=permit,csrfmiddlewaretoken=token));self.assertEqual(r.status_code,200)
        self.assertEqual(c.post(url,self.payload(action='apply',owner_permit=permit,review_token=r.context['review_token'],confirm='approve-profile-only')).status_code,302)
        self.assertEqual(PatientProfile.objects.count(),0)
    def test_host_mint_no_file_input_and_no_pii(self):
        msg={**self.facts(),'actor':self.owner.username,'owner_approved':True};out=io.StringIO()
        with patch('sys.stdin',io.TextIOWrapper(io.BytesIO(json.dumps(msg).encode()))):call_command('mint_crm_profiles_permit',stdout=out)
        token=out.getvalue().strip();payload=decode_permit(token,self.owner)
        self.assertEqual(set(payload),{'schema','scope','actor','nonce','manifest_sha256','profile_sha256','finance_sha256','approval_ref'})
        self.assertEqual(payload['manifest_sha256'],self.facts()['manifest_sha256'])
        self.assertEqual(PatientProfile.objects.count(),0)
        msg['owner_approved']=False;out=io.StringIO()
        with patch('sys.stdin',io.TextIOWrapper(io.BytesIO(json.dumps(msg).encode()))),self.assertRaises(CommandError):call_command('mint_crm_profiles_permit',stdout=out)
        self.assertEqual(out.getvalue(),'')
