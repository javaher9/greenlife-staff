"""Browser test of the actual Local Asterisk encrypted Opus output.
Only invoked with the private CI fixture bundle. No production URLs/data.
"""
import json,os,stat,uuid,unittest
from pathlib import Path
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse,Http404
from django.db import close_old_connections
from concurrent.futures import ThreadPoolExecutor
from django.test import Client,LiveServerTestCase,override_settings
from django.urls import clear_url_caches,path
from django.utils.html import format_html
from django.views.decorators.cache import never_cache
from core.phone_assistant_desk_views import _owner
from core.phone_vault_playback_fixture import make_synthetic_playback,synthetic_owner_policy
if os.environ.get("GL_SYNTHETIC_PHASE4_BUNDLE"):
    from recording_vault_v2 import PrivateRecordingVault,AuthenticatedOwner,AccessDenied

urlpatterns=[]

def bundle_read(folder,name,max_bytes):
    p=folder/name
    s=p.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077 or s.st_size>max_bytes:
        raise ValueError("private synthetic bundle invalid")
    return p.read_bytes()

@unittest.skipUnless(os.environ.get("GL_SYNTHETIC_PHASE4_BUNDLE"),"actual Local synthetic fixture required")
@override_settings(ROOT_URLCONF=__name__,GL_SYNTHETIC_VAULT_FIXTURE=True)
class RealLocalVaultBrowserTests(LiveServerTestCase):
    def setUp(self):
        global urlpatterns
        folder=Path(os.environ["GL_SYNTHETIC_PHASE4_BUNDLE"])
        if not folder.is_absolute() or folder.is_symlink() or folder.stat().st_mode&0o077:
            raise ValueError("private synthetic bundle required")
        data=json.loads(bundle_read(folder,"manifest.json",1024))
        assert set(data)=={"mode","current","rotated","withdrawn"} and data["mode"]=="synthetic-local-only"
        self.ids={k:uuid.UUID(data[k]) for k in ("current","rotated","withdrawn")}
        assert len(set(self.ids.values()))==3
        self.owner=get_user_model().objects.create_superuser(pk=42,username="phase4-owner",password="fixture",email="none@example.invalid")
        self.other=get_user_model().objects.create_superuser(pk=43,username="phase4-other",password="fixture",email="none@example.invalid")
        self.person=get_user_model().objects.create_user(pk=44,username="phase4-visitor",password="fixture")
        self.cookies={}
        for user in (self.owner,self.other,self.person):
            c=Client();c.force_login(user)
            self.cookies[user.pk]=c.cookies[settings.SESSION_COOKIE_NAME].value
        self.vault=PrivateRecordingVault(folder/"vault",bundle_read(folder,"key.fixture",32),synthetic_owner_policy,mode="synthetic")
        playback=make_synthetic_playback(self.vault,mode="synthetic")
        @never_cache
        def archive(request):
            if not _owner(request.user):raise PermissionDenied
            actor=AuthenticatedOwner(str(request.user.pk),request.session)
            try:self.vault.read(actor,self.ids["current"])
            except AccessDenied:raise Http404 from None
            return HttpResponse(format_html('<html lang="fa" dir="rtl"><h1>آرشیو آزمایشی مکالمه</h1><audio id="recording" controls preload="none" src="/fixture/{}/"></audio></html>',self.ids["current"]),headers={"Cache-Control":"private, no-store"})
        urlpatterns=[path("fixture/<uuid:call_uuid>/",playback),path("archive/",archive)]
        clear_url_caches()
        self.addCleanup(clear_url_caches)

    def browser_login(self,context,user):
        context.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":self.cookies[user.pk],"url":self.live_server_url}])

    def test_actual_recording_browser_playback_and_revocation(self):
        from playwright.sync_api import sync_playwright
        uri=lambda k:self.live_server_url+f"/fixture/{self.ids[k]}/"
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True,args=["--autoplay-policy=no-user-gesture-required"])
            ctx=browser.new_context()
            self.browser_login(ctx,self.owner)
            page=ctx.new_page()
            r=page.goto(self.live_server_url+"/archive/")
            self.assertEqual(r.status,200)
            media=page.locator("#recording")
            self.assertEqual(media.count(),1)
            # Actual browser decoding and playback, not a fake OggS header.
            info=media.evaluate("""async a => {
              if (!a.canPlayType('audio/ogg; codecs=opus')) throw Error('Opus unavailable');
              await a.play();
              await Promise.race([new Promise(r=>a.addEventListener('ended',r,{once:true})),new Promise(r=>setTimeout(r,1800))]);
              return {duration:a.duration,current:a.currentTime,ready:a.readyState,error:a.error && a.error.code};
            }""")
            self.assertIsNone(info["error"]);self.assertGreater(info["duration"],0)
            self.assertGreater(info["current"],0)
            full=ctx.request.get(uri("current"))
            self.assertEqual(full.status,200);self.assertTrue(full.body().startswith(b"OggS"))
            self.assertIn("no-store",full.headers["cache-control"])
            part=ctx.request.get(uri("current"),headers={"Range":"bytes=0-31"})
            self.assertEqual(part.status,206);self.assertEqual(part.body(),full.body()[:32])
            for key in ("rotated","withdrawn"):
                self.assertEqual(ctx.request.get(uri(key)).status,404)
            for user in (self.other,self.person,None):
                denied_ctx=browser.new_context()
                if user is not None:self.browser_login(denied_ctx,user)
                self.assertIn(denied_ctx.request.get(uri("current")).status,(403,404))
                self.assertIn(denied_ctx.request.get(self.live_server_url+"/archive/").status,(403,404))
                denied_ctx.close()
            # Same browser session, user revoked after initial playback.
            # Playwright's sync API has a running event loop in this thread.
            # Keep Django DB operations in a separate synchronous worker.
            def revoke():
                close_old_connections()
                try:
                    return get_user_model().objects.filter(pk=self.owner.pk).update(is_active=False)
                finally:close_old_connections()
            with ThreadPoolExecutor(max_workers=1) as executor:
                self.assertEqual(executor.submit(revoke).result(timeout=5),1)
            self.assertIn(ctx.request.get(uri("current"),headers={"Range":"bytes=0-31"}).status,(403,404))
            ctx.close();browser.close()
        print("STAFF_CHROMIUM_ACTUAL_LOCAL_OPUS_PLAYED_RANGE_OWNER_ONLY_ROTATION_WITHDRAWAL_AND_REVOKED_SESSION_DENIED",flush=True)
