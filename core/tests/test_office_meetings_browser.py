"""Synthetic live-server browser guard; never contacts GreenLife production."""
import os
from datetime import timedelta
from pathlib import Path
from importlib.util import find_spec
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog, EmployeeProfile, MeetingActionItem, MeetingMinute, ScoreEvent, Task


@skipUnless(find_spec('playwright'), 'Requires Playwright')
@override_settings(EXECUTIVE_USERNAMES={'office-browser-owner'}, PAYROLL_OWNER_USERNAMES={'office-browser-owner'},
                   SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False, SECURE_SSL_REDIRECT=False)
class OfficeMeetingsBrowserTests(StaticLiveServerTestCase):
    def person(self, username, role, fullname):
        user = User.objects.create_user(username, first_name=fullname)
        EmployeeProfile.objects.filter(user=user).update(role=role, is_active=True)
        return user

    def test_meeting_and_self_completion_live_browser_at_six_widths(self):
        from playwright.sync_api import sync_playwright
        owner = self.person('office-browser-owner', 'admin', 'مدیر آزمایشی')
        colleague = self.person('office-browser-colleague', 'employee', 'همکار آزمایشی')
        self.person('office-browser-referrer', 'referrer', 'معرف آزمایشی')
        self.person('office-browser-other', 'employee', 'همکار دوم آزمایشی')
        today = timezone.localdate()
        old_meeting = MeetingMinute.objects.create(title='جلسه قدیمی آزمایشی', meeting_date=today-timedelta(days=45))
        completed_meeting = MeetingMinute.objects.create(title='جلسه بایگانی آزمایشی', status='closed',
                                                          meeting_date=today-timedelta(days=60))
        item = MeetingActionItem.objects.create(meeting=old_meeting, title='مصوبه باز آزمایشی',
                    assigned_to=colleague, due_date=today-timedelta(days=2), status='doing')
        MeetingActionItem.objects.create(meeting=completed_meeting,title='مصوبه انجام‌شده آزمایشی',
                                         assigned_to=colleague,status='done')
        task = Task.objects.create(title='واگذاری آزمایشی مدیر',created_by=owner,assigned_to=colleague,status='doing')
        login = Client(); login.force_login(owner)
        cookie = login.cookies[settings.SESSION_COOKIE_NAME].value
        url = self.live_server_url + reverse('executive_workspace')
        artifacts = os.environ.get('OFFICE_BROWSER_ARTIFACTS')
        if artifacts:
            Path(artifacts).mkdir(exist_ok=True,parents=True)
        def capture(page,name):
            if artifacts:
                page.screenshot(path=str(Path(artifacts)/name),full_page=True,animations='disabled')
        with sync_playwright() as driver:
            browser = driver.chromium.launch()
            try:
                for width,height in [(320,720),(390,844),(768,1024),(1024,768),(1366,768),(2048,1152)]:
                    page = browser.new_page(viewport={'width':width,'height':height},reduced_motion='reduce')
                    try:
                        page.context.add_cookies([{'name':settings.SESSION_COOKIE_NAME,'value':cookie,'url':self.live_server_url}])
                        response=page.goto(url+'?tab=meetings')
                        self.assertEqual(response.status,200)
                        focus = page.locator('.nb-meeting-focus')
                        focus.wait_for(state='visible')
                        self.assertTrue(page.locator('.nb-meeting-index').is_visible())
                        card = page.locator(f'.nb-meeting-action[data-action-id="{item.pk}"]')
                        self.assertTrue(card.is_visible())
                        self.assertTrue(card.get_by_text('عقب‌افتاده',exact=True).is_visible())
                        self.assertTrue(page.locator('.nb-meeting-archive').get_by_text('جلسه بایگانی آزمایشی').is_visible())
                        self.assertTrue(page.locator('#my-office').evaluate(
                            "e=>e.scrollWidth<=e.clientWidth+2"),f'Office horizontal overflow at {width}px')
                        for selector in ('.nb-meeting-focus','.nb-meeting-index','.nb-meeting-action'):
                            self.assertTrue(page.locator(selector).first.evaluate(
                                "e=>e.scrollWidth<=e.clientWidth+2"),f'{selector} overflows at {width}px')
                        capture(page,f'meetings-{width}.png')

                        response=page.goto(url+'?tab=tasks');self.assertEqual(response.status,200)
                        delegated=page.locator('#office-delegated [data-office-task]').filter(has_text=task.title)
                        delegated.wait_for(state='visible')
                        self.assertTrue(delegated.get_by_role('button',name='✓ خودم انجام دادم').is_visible())
                        chooser=delegated.locator('details.office-delegate').filter(has=page.locator('select[name=assigned_to]'))
                        chooser.locator('summary').click()
                        chooser.locator('button.person-trigger').click()
                        modal=page.locator('dialog#office-people[open]')
                        modal.wait_for(state='visible')
                        self.assertTrue(modal.get_by_role('button',name='همکار آزمایشی').is_visible())
                        self.assertEqual(modal.get_by_role('button',name='معرف آزمایشی').count(),0)
                        capture(page,f'picker-{width}.png')
                        modal.get_by_role('button',name='انصراف').click()
                        capture(page,f'tasks-{width}.png')
                    finally:
                        page.close()

                page=browser.new_page(viewport={'width':1366,'height':768})
                page.context.add_cookies([{'name':settings.SESSION_COOKIE_NAME,'value':cookie,'url':self.live_server_url}])
                page.goto(url+'?tab=meetings')
                with page.expect_response(lambda r:r.request.method=='POST' and r.status==302):
                    page.locator(f'.nb-meeting-action[data-action-id="{item.pk}"]').get_by_role('button',name='✓ انجام شد').click()
                page.wait_for_url(url+'?tab=meetings')
                self.assertEqual(page.locator(f'.nb-meeting-action[data-action-id="{item.pk}"]').count(),0)
                page.goto(url+'?tab=tasks')
                with page.expect_response(lambda r:r.request.method=='POST' and r.status==302):
                    page.locator('#office-delegated [data-office-task]').filter(has_text=task.title).get_by_role('button',name='✓ خودم انجام دادم').click()
                page.wait_for_url(url)
                self.assertEqual(page.locator('#office-delegated [data-office-task]').filter(has_text=task.title).count(),0)
                page.close()
            finally:
                browser.close()
        item.refresh_from_db();task.refresh_from_db()
        self.assertEqual(item.status,'done')
        self.assertEqual((task.status,task.assigned_to_id),('done',owner.pk))
        self.assertTrue(AuditLog.objects.filter(action='executive_self_complete',object_id=str(task.pk),
                                                metadata__previous_assignee_id=colleague.pk).exists())
        self.assertFalse(ScoreEvent.objects.filter(user=colleague).exists())
