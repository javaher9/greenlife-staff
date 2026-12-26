"""Actual mobile consultant finance form, synthetic receipts only."""
from importlib.util import find_spec
from unittest import skipUnless
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client
from django.urls import reverse
from core.models import Branch, EmployeeProfile, FlowerAttributionDecision, FinancialTransaction


@skipUnless(find_spec('playwright'), 'Requires Playwright')
class FinanceEntryFlowerBrowserTests(StaticLiveServerTestCase):
    def test_mobile_consultant_can_propose_and_receptionist_cannot(self):
        from playwright.sync_api import sync_playwright
        branch=Branch.objects.create(name='مرکز آزمایشی مالی')
        def staff(name, role):
            u=User.objects.create_user(name)
            EmployeeProfile.objects.filter(user=u).update(role=role,branch=branch,is_active=True)
            return u
        flower=staff('flower-fixture','call_center')
        consultant=staff('consultant-fixture','consultant')
        reception=staff('reception-fixture','receptionist')
        sessions=[]
        for actor in (consultant,reception):
            client=Client()
            client.force_login(actor)
            sessions.append((actor==consultant,client.cookies[settings.SESSION_COOKIE_NAME].value))
        url=self.live_server_url+reverse('finance_entry')
        with sync_playwright() as p:
            browser=p.chromium.launch()
            try:
                for is_consultant,session in sessions:
                    page=browser.new_page(viewport={'width':390,'height':844})
                    page.context.add_cookies([{'name':settings.SESSION_COOKIE_NAME,'value':session,'url':self.live_server_url}])
                    page.goto(url)
                    selector=page.locator('#id_proposed_flower')
                    if not is_consultant:
                        self.assertEqual(selector.count(),0)
                        page.close()
                        continue
                    selector.wait_for(state='visible')
                    self.assertFalse(page.locator('#id_flower_phone').is_visible())
                    selector.select_option(str(flower.pk))
                    page.locator('#id_flower_phone').wait_for(state='visible')
                    page.locator('#id_flower_phone').fill('09000000009')
                    page.locator('#id_flower_evidence').fill('مرجع آزمایشی ثبت مالی')
                    page.locator('#id_person_name').fill('مراجعه کننده ساختگی')
                    page.locator('#id_amount').fill('200000000')
                    page.locator('#id_sale_reason').select_option('device_package')
                    page.locator('#id_sale_origin').select_option('branch_walk_in')
                    page.locator('#id_payment_method').select_option('Cash')
                    page.locator('#id_cash_currency').select_option('IRR')
                    with page.expect_response(lambda r: r.url==url and r.request.method=='POST') as result:
                        page.locator('#financeSubmitButton').click()
                    self.assertEqual(result.value.status,302)
                    page.locator('.fin-today-mobile').get_by_text('گل پیشنهادی؛ در انتظار تأیید مالی').wait_for(state='visible')
                    page.close()
            finally:
                browser.close()
        receipt=FinancialTransaction.objects.get(recorded_by=consultant)
        self.assertEqual(receipt.review_status,'pending')
        self.assertIsNone(receipt.call_center_owner_id)
        d=FlowerAttributionDecision.objects.get(receipt=receipt)
        self.assertEqual((d.flower_id,d.status),(flower.pk,'pending'))
