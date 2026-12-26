"""Actual call-plaque browser click, on synthetic records and mocked AMI only."""
from contextlib import contextmanager
from importlib.util import find_spec
import json
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client
from django.urls import reverse
from core.models import Branch, EmployeeProfile, ReferralLead, ReferralProfile


@skipUnless(find_spec("playwright"),"Requires Playwright")
class OneClickBrowserTests(StaticLiveServerTestCase):
    def test_same_button_only_enrolled_test_lead_queues_fake_ami(self):
        from playwright.sync_api import sync_playwright
        branch=Branch.objects.create(name="مرکز ساختگی مرورگر")
        worker=User.objects.create_user("browser-tavana",last_name="توانا")
        other=User.objects.create_user("browser-other")
        for u in (worker,other):
            EmployeeProfile.objects.filter(user=u).update(role="call_center",branch=branch,is_active=True)
        ref=ReferralProfile.objects.create(user=other,referral_code="ONECLICK-BROWSER",created_by=other)
        lead=ReferralLead.objects.create(referrer=ref,full_name="تست ساختگی تماس",phone="09000000001",assigned_to=worker.profile)
        otherlead=ReferralLead.objects.create(referrer=ref,full_name="تست کاربر دیگر",phone="09000000002",assigned_to=other.profile)
        cfg={"enabled":True,"mode":"test","line":"40332149","operator_id":worker.pk,"operator_username":worker.username,
             "extension":"321","host":"pbx.invalid","username":"fake","secret":"fake","test_phone_numbers":["09000000001","09000000002"]}
        signed_in = []
        for u, item in ((worker, lead), (other, otherlead)):
            client = Client()
            client.force_login(u)
            signed_in.append((u == worker, item.pk, client.cookies[settings.SESSION_COOKIE_NAME].value))
        ami=Mock()
        @contextmanager
        def fake(_):
            yield ami
        with patch.dict("os.environ",{"GREENLIFE_ONECLICK_BANAFSHE_AMI":json.dumps(cfg)}),patch("core.phone_oneclick._open_ami",side_effect=fake),sync_playwright() as driver:
            browser=driver.chromium.launch()
            try:
                for is_worker, lead_pk, session_cookie in signed_in:
                    page=browser.new_page(viewport={"width":1280,"height":800})
                    page.context.add_cookies([{"name":settings.SESSION_COOKIE_NAME,"value":session_cookie,"url":self.live_server_url}])
                    page.goto(self.live_server_url+reverse("call_center_lead",args=[lead_pk]))
                    page.locator("[data-call-plaque-url]").first.click()
                    button=page.locator("dialog[open] [data-cp-dial]")
                    if is_worker:
                        button.filter(has_text="تماس با ویپ").wait_for()
                        self.assertEqual(button.get_attribute("href"),"#")
                        self.assertEqual(page.locator("dialog[open] [data-cp-dial]").count(),1)
                        with page.expect_response(lambda res:"/oneclick-pilot/" in res.url and res.request.method=="POST") as result:
                            button.click()
                        self.assertEqual(result.value.status,202)
                        page.get_by_text("درخواست تماس به داخلی بنفشه ارسال شد؛ منتظر زنگ داخلی باشید.").wait_for()
                        self.assertEqual(ami.command.call_count,1)
                    else:
                        button.filter(has_text="شماره‌گیری").wait_for()
                        self.assertTrue(button.get_attribute("href").startswith("tel:"))
                        self.assertEqual(ami.command.call_count,1)
                    page.close()
            finally:
                browser.close()
        lead.refresh_from_db()
        self.assertEqual(lead.status,"new")
