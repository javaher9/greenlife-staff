"""Synthetic PostgreSQL-only concurrency acceptance, no production data.
Run with a dedicated loopback PostgreSQL service and Django TEST database.
This deliberately overlaps snapshots before the advisory lock; a replay with
already-existing profiles exercises the nonce audit predicate independently of
PatientProfile unique-phone constraints. Never point at a real DB.
"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Barrier,local
from unittest import skipUnless
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError,OperationalError,connection,connections,close_old_connections
from django.test import TransactionTestCase,override_settings
from core.crm_profiles_only import apply_profiles,preview_profiles
from core.crm_profiles_permits import mint_permit,PERMIT_ACTION
from core.models import PatientProfile,AuditLog
from core.tests.test_crm_profiles_only import ProfilesOnlyTests as Fixtures

@skipUnless(connection.vendor=='postgresql','Requires isolated PostgreSQL, not SQLite')
@override_settings(CRM_APPROVED_BATCH_APPLY_USERNAMES='',CRM_APPROVED_BATCH_APPLY_ENABLED=False,
    CRM_PROFILES_ONLY_USERNAMES='',CRM_PROFILES_ONLY_APPLY_ENABLED=False,CRM_PROFILES_ONLY_APPROVED_MANIFEST_SHA256='')
class ProfilesPermitPostgresReplayTests(TransactionTestCase):
    def setUp(self):
        # Fail before any synthetic setup if invoked against a non-test or non-loopback DB.
        self.assertIn(connection.settings_dict['HOST'],('127.0.0.1','localhost','::1'))
        self.assertTrue(str(connection.settings_dict['NAME']).startswith('test_'))
        Fixtures.setUp(self)
    raw=Fixtures.raw
    counts=Fixtures.counts
    def mint(self):
        return mint_permit(self.owner,{'manifest_sha256':sha256(self.raw()).hexdigest(),
          'profile_sha256':sha256(self.p).hexdigest(),'finance_sha256':sha256(self.f).hexdigest(),
          'approval_ref':self.m['approval_ref']})
    def overlapping(self,permit,expected):
        import core.crm_profiles_permits as permits
        real_decode=permits.decode_permit;barrier=Barrier(2,timeout=15);seen=local();actor_id=self.owner.pk
        # First permission check is in the transaction, before advisory lock.
        # Both sessions establish their SERIALIZABLE snapshot, then both proceed.
        # Second check after lock must not re-enter barrier.
        def synchronize(token,actor):
            value=real_decode(token,actor)
            if not getattr(seen,'arrived',False):
                seen.arrived=True
                with connections['default'].cursor() as cur:
                    cur.execute('SHOW transaction_isolation');mode=cur.fetchone()[0]
                if mode!='serializable':raise AssertionError('not serializable')
                barrier.wait()
            return value
        def attempt():
            close_old_connections();db=connections['default']
            try:
                with db.cursor() as cur:
                    cur.execute("SET lock_timeout = '15s'")
                    cur.execute("SET statement_timeout = '25s'")
                actor=get_user_model().objects.get(pk=actor_id)
                result=apply_profiles(self.p,self.f,self.raw(),actor=actor,approved=True,expected_digest=expected,owner_permit=permit)
                return ('committed',result)
            except PermissionDenied:return ('denied',None)
            except IntegrityError:return ('integrity',None)
            except OperationalError as e:
                if getattr(e.__cause__,'sqlstate',None) not in ('40001','40P01','55P03'):raise
                return ('serialization_or_lock',None)
            finally:db.close()
        with patch.object(permits,'decode_permit',side_effect=synchronize):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures=[pool.submit(attempt) for _ in range(2)]
                outcomes=[f.result(timeout=45) for f in futures]
        return outcomes
    def assert_one_commit(self,outcomes,created,unchanged):
        self.assertEqual(len([v for status,v in outcomes if status=='committed']),1,outcomes)
        result=next(v for status,v in outcomes if status=='committed')
        self.assertEqual(result,{'profiles_created':created,'profiles_filled':0,'profiles_unchanged':unchanged,'receipts_created':0})
        self.assertEqual(AuditLog.objects.filter(action=PERMIT_ACTION).count(),1)
    def test_overlap_create_same_permit_one_commit(self):
        before=self.counts();plan=preview_profiles(self.p,self.f,self.raw());self.assertEqual(plan['summary']['create'],2)
        outcomes=self.overlapping(self.mint(),plan['digest']);self.assert_one_commit(outcomes,2,0)
        self.assertEqual(PatientProfile.objects.count(),2);self.assertEqual(self.counts(),before)
        self.assertEqual(AuditLog.objects.filter(action='farsicom_profiles_only').count(),2)
    def test_overlap_already_existing_same_permit_one_consumption_even_without_unique_patient_write(self):
        before=self.counts();plan=preview_profiles(self.p,self.f,self.raw())
        # Synthetic prior registration through existing legacy route only;
        # ensures both contenders have an unchanged/no-op patient plan.
        with override_settings(CRM_APPROVED_BATCH_APPLY_USERNAMES=self.owner.username,
            CRM_PROFILES_ONLY_USERNAMES=self.owner.username,CRM_PROFILES_ONLY_APPLY_ENABLED=True,
            CRM_PROFILES_ONLY_APPROVED_MANIFEST_SHA256=sha256(self.raw()).hexdigest()):
            self.assertEqual(apply_profiles(self.p,self.f,self.raw(),actor=self.owner,approved=True,expected_digest=plan['digest'])['profiles_created'],2)
        current=preview_profiles(self.p,self.f,self.raw());self.assertEqual(current['summary']['unchanged'],2)
        prior_audits=AuditLog.objects.filter(action='farsicom_profiles_only').count()
        outcomes=self.overlapping(self.mint(),current['digest']);self.assert_one_commit(outcomes,0,2)
        self.assertEqual(PatientProfile.objects.count(),2);self.assertEqual(self.counts(),before)
        self.assertEqual(AuditLog.objects.filter(action='farsicom_profiles_only').count(),prior_audits)
