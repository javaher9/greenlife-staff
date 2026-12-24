"""Private synthetic Staff route; real login/session and encrypted vault checks."""
import os,tempfile,uuid
from pathlib import Path
from django.contrib.auth import get_user_model
from django.test import TestCase,override_settings
from django.urls import path,clear_url_caches
from core.phone_vault_playback_fixture import make_synthetic_playback,synthetic_owner_policy
from recording_vault_v2 import PrivateRecordingVault

urlpatterns=[]

@override_settings(ROOT_URLCONF=__name__,GL_SYNTHETIC_VAULT_FIXTURE=True)
class VaultPlaybackFixtureTests(TestCase):
    def setUp(self):
        global urlpatterns
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.dir=Path(self.tmp.name);self.dir.chmod(0o700)
        self.owner=get_user_model().objects.create_superuser(username="fixture-owner",password="fixture-only",email="owner@example.invalid")
        self.other=get_user_model().objects.create_superuser(username="fixture-other",password="fixture-only",email="other@example.invalid")
        self.person=get_user_model().objects.create_user(username="fixture-user",password="fixture-only")
        self.clock=100.
        self.vault=PrivateRecordingVault(self.dir,os.urandom(32),synthetic_owner_policy,mode="synthetic",clock=lambda:self.clock,retention_seconds=10)
        self.call=uuid.uuid4();self.opus=b"OggS"+b"container-test-bytes"
        self.vault.seal_synthetic(self.call,str(self.owner.pk),self.opus)
        urlpatterns=[path("fixture/<uuid:call_uuid>/",make_synthetic_playback(self.vault,mode="synthetic"))]
        clear_url_caches();self.addCleanup(clear_url_caches)
        self.url=f"/fixture/{self.call}/"
    def test_owner_can_play_encrypted_data_and_seek(self):
        raw=(self.dir/(self.call.hex+".sealed")).read_bytes()
        self.assertNotIn(self.opus,raw)
        self.client.force_login(self.owner)
        r=self.client.get(self.url)
        self.assertEqual((r.status_code,r.content),(200,self.opus))
        self.assertEqual(r["Content-Type"],"audio/ogg");self.assertIn("no-store",r["Cache-Control"])
        r=self.client.get(self.url,HTTP_RANGE="bytes=2-6")
        self.assertEqual((r.status_code,r.content),(206,self.opus[2:7]))
        self.assertEqual(r["Content-Range"],f"bytes 2-6/{len(self.opus)}")
        r=self.client.head(self.url)
        self.assertEqual((r.status_code,r.content),(200,b""))
        self.assertEqual(r["Content-Length"],str(len(self.opus)))
    def test_non_owner_and_body_override_denied(self):
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.client.force_login(self.person)
        self.assertEqual(self.client.get(self.url,{"owner":self.owner.pk}).status_code,403)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url,{"owner":self.owner.pk},HTTP_RANGE="bytes=0-2").status_code,404)
    def test_expiration_and_current_session_rechecked(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url).status_code,200)
        self.clock=110
        self.assertEqual(self.client.get(self.url).status_code,404)
        self.assertFalse((self.dir/(self.call.hex+".sealed")).exists())
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code,403)
    def test_invalid_range_and_wrong_uuid(self):
        self.client.force_login(self.owner)
        for bad in ("bytes=999-","bytes=0-2,4-5","bytes=-0","invalid"):
            self.assertEqual(self.client.get(self.url,HTTP_RANGE=bad).status_code,416)
        self.assertEqual(self.client.get(f"/fixture/{uuid.uuid4()}/").status_code,404)
    @override_settings(GL_SYNTHETIC_VAULT_FIXTURE=False)
    def test_feature_disabled_and_no_public_factory(self):
        with self.assertRaises(ValueError):make_synthetic_playback(self.vault,mode="synthetic")
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url).status_code,403)
