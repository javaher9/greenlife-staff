"""Actual mobile consultant finance form, synthetic receipts only."""
from importlib.util import find_spec
from unittest import skipUnless
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client
from django.urls import reverse
from core.models import Branch, Country, EmployeeProfile, FlowerAttributionDecision, FinancialTransaction


@skipUnless(find_spec('playwright'), 'Requires Playwright')
class FinanceEntryFlowerBrowserTests(StaticLiveServerTestCase):
    def setUp(self):
        # TransactionTestCase flushes migration-seeded country rows after each
        # browser test. Recreate the test market explicitly, not by test order.
        Country.objects.get_or_create(code='IR',defaults={
            'name_english':'Iran','name_local':'ایران','is_active':True})
        super().setUp()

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

    def test_inline_finance_dropdown_reopens_and_changes_without_leaving_report(self):
        from decimal import Decimal
        from django.utils import timezone
        from playwright.sync_api import sync_playwright
        branch=Branch.objects.create(name='مرکز آزمایشی')
        owner=User.objects.create_superuser('admin',email='',password='unused')
        a=User.objects.create_user('abbasi')
        b=User.objects.create_user('tavana')
        pounak=Branch.objects.create(name='پونک نمونه')
        arghavan=User.objects.create_user('synthetic-hosseini',last_name='حسینی')
        EmployeeProfile.objects.filter(user=arghavan).update(role='consultant',branch=pounak,is_active=True)
        for u in (a,b):
            EmployeeProfile.objects.filter(user=u).update(role='call_center',branch=branch,is_active=True)
        receipt=FinancialTransaction.objects.create(source='manual',branch=branch,
            occurred_at=timezone.now(),amount=Decimal('200000000'),entry_type='inc',
            review_status='approved',person_name='داده آزمایشی',sale_reason='device_package')
        client=Client()
        client.force_login(owner)
        target=self.live_server_url+reverse('finance_dashboard')+'?period=today'
        with sync_playwright() as p:
            browser=p.chromium.launch()
            try:
                page=browser.new_page(viewport={'width':1366,'height':768})
                page.context.add_cookies([{'name':settings.SESSION_COOKIE_NAME,
                    'value':client.cookies[settings.SESSION_COOKIE_NAME].value,'url':self.live_server_url}])
                page.goto(target)
                item=page.locator('[data-flower-inline]')
                summary=item.locator('summary')
                self.assertTrue(summary.evaluate('e=>{const b=e.getBoundingClientRect(), c=e.closest("td").getBoundingClientRect();return b.left>=c.left+2 && b.right<=c.right-2}'))
                # The icon-only shortcut stays aligned and borderless.
                bulb=page.locator('.gl-idea-quick')
                self.assertEqual(bulb.inner_text().strip(),'')
                self.assertTrue(bulb.evaluate('e=>{const b=e.getBoundingClientRect(),a=e.parentElement.querySelector(".gl-alert-link").getBoundingClientRect(),s=getComputedStyle(e);return (Math.abs((b.top+b.bottom-a.top-a.bottom)/2)<3) && parseFloat(s.borderLeftWidth)===0 && b.width>=40}'))
                summary.get_by_text('بدون انتصاب').click()
                self.assertTrue(item.locator('select').evaluate('e=>{const b=e.getBoundingClientRect(),c=e.closest("td").getBoundingClientRect();return b.left>=c.left+2 && b.right<=c.right-2 && getComputedStyle(e).colorScheme.includes("dark")}'))
                item.locator('select').select_option(str(arghavan.pk))
                with page.expect_response(lambda r: '/inline/' in r.url and r.request.method=='POST') as result:
                    item.get_by_role('button',name='تأیید').click()
                self.assertEqual(result.value.status,200)
                page.wait_for_load_state('load')
                item.locator('summary').get_by_text('ارغوان',exact=True).wait_for(state='visible')
                self.assertEqual(page.url,target)
                item.locator('summary').click()
                item.locator('select').select_option(str(b.pk))
                with page.expect_response(lambda r: '/inline/' in r.url and r.request.method=='POST') as result:
                    item.get_by_role('button',name='اصلاح').click()
                self.assertEqual(result.value.status,200)
                item.locator('summary').get_by_text('بنفشه',exact=True).wait_for(state='visible')
                self.assertEqual(page.url,target)
            finally:
                browser.close()
        receipt.refresh_from_db()
        self.assertEqual(receipt.amount,Decimal('200000000'))
        self.assertIsNone(receipt.call_center_owner_id)
        self.assertEqual(receipt.flower_attribution_decision.flower_id,b.pk)
