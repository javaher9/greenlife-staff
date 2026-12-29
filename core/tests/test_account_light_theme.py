from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from core.models import Branch, EmployeeProfile

class AccountLightThemeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        branch=Branch.objects.create(name='Synthetic branch')
        for username, theme, role in [('light-account','light','internal_manager'),('peer-account','default','internal_manager'),('dark-owner','default','admin'),('synthetic-staff','default','employee')]:
            user=User.objects.create_user(username=username, password='synthetic-example-123')
            EmployeeProfile.objects.update_or_create(user=user,defaults={'role':role,'preferred_theme':theme,'branch':branch,'is_active':True})

    def assert_theme(self, response, light):
        self.assertEqual(response.status_code,200)
        assertion = self.assertContains if light else self.assertNotContains
        assertion(response,'id="gl-account-light"')
        assertion(response,'core/account-light.css?v=2')

    def test_account_scope_and_refresh(self):
        for username, light in [('light-account', True),('peer-account', False),('dark-owner',False)]:
            self.client.force_login(User.objects.get(username=username))
            for route in ['branch_live_dashboard','employee_list','lead_management_dashboard','management_all_leads','meeting_minute_list','report_list','action_center','notifications','profile','internal_messages','task_list','attendance_team','internal_requests','blackboard_manage','sales_targets_dashboard']:
                with self.subTest(username=username,route=route):
                    response=self.client.get(reverse(route))
                    if username=='dark-owner' and response.status_code in (302,403): continue
                    self.assert_theme(response,light)
                    if username in ('light-account','peer-account'):
                        check=self.assertContains if light else self.assertNotContains
                        check(response,'data-role="internal_manager"')
        self.client.logout()

    def test_does_not_grant_finance_access(self):
        self.client.force_login(User.objects.get(username='light-account'))
        self.assertEqual(self.client.get('/finance/').status_code,302)
        self.assertEqual(self.client.get('/api/management/finance/summary/').status_code,403)
        light_status=self.client.get('/referrals/').status_code
        self.client.force_login(User.objects.get(username='peer-account'))
        self.assertEqual(self.client.get('/referrals/').status_code,light_status)

    def test_existing_account_default_and_switch(self):
        self.client.force_login(User.objects.get(username='peer-account'))
        self.assert_theme(self.client.get(reverse('employee_list')),False)
        EmployeeProfile.objects.filter(user__username='peer-account').update(preferred_theme='light')
        self.assert_theme(self.client.get(reverse('employee_list')),True)
        EmployeeProfile.objects.filter(user__username='peer-account').update(preferred_theme='default')
        self.assert_theme(self.client.get(reverse('employee_list')),False)

    def test_internal_manager_home_and_menu_are_personalized(self):
        from html.parser import HTMLParser
        class NavLinks(HTMLParser):
            def __init__(self):
                super().__init__();self.nav=False;self.links=set()
            def handle_starttag(self,tag,attrs):
                attrs=dict(attrs)
                if tag=='nav' and attrs.get('class')=='app-nav':
                    self.nav=True
                if self.nav and tag=='a' and attrs.get('href','').startswith('/'):
                    self.links.add(attrs['href'])
            def handle_endtag(self,tag):
                if tag=='nav' and self.nav:self.nav=False
        def links(user):
            self.client.force_login(User.objects.get(username=user))
            parser=NavLinks();parser.feed(self.client.get(reverse('branch_live_dashboard')).content.decode())
            return parser.links
        legacy=links('peer-account')
        chosen=links('light-account')
        self.assertIn(reverse('internal_manager_office'),chosen)
        self.assertNotIn(reverse('internal_manager_office'),legacy)
        self.assertTrue(legacy-{'/','/profile/','/logout/'}<=chosen,(legacy-{'/','/profile/','/logout/'})-chosen)
        self.assertContains(self.client.get(reverse('branch_live_dashboard')),'href="/profile/"')
        self.assertContains(self.client.get(reverse('branch_live_dashboard')),'href="/logout/"')
        self.assertNotIn('/finance/',chosen)
        self.assertNotIn('/my-office/',chosen)
        self.assertRedirects(self.client.get('/'),reverse('internal_manager_office'),fetch_redirect_response=False)
        self.client.force_login(User.objects.get(username='peer-account'))
        self.assertRedirects(self.client.get('/'),'/live/',fetch_redirect_response=False)

    def test_only_existing_payment_rights_generate_shortcuts(self):
        self.client.force_login(User.objects.get(username='light-account'))
        def page():return self.client.get(reverse('branch_live_dashboard'))
        for target in ['#requestPanel','#assignedPayments','#expensePanel']:
            self.assertNotContains(page(), reverse('payments_workspace')+target)
        EmployeeProfile.objects.filter(user__username='light-account').update(can_request_payments=True)
        self.assertContains(page(),reverse('payments_workspace')+'#requestPanel')
        self.assertNotContains(page(),reverse('payments_workspace')+'#assignedPayments')
        self.assertNotContains(page(),reverse('payments_workspace')+'#expensePanel')

    def test_internal_manager_dashboard_never_loads_executive_amounts(self):
        from django.test.utils import CaptureQueriesContext
        from django.db import connection
        from core.templatetags.management_dashboard_metrics import internal_manager_dashboard_metrics
        with CaptureQueriesContext(connection) as captured:
            data=internal_manager_dashboard_metrics()
        self.assertLessEqual(len(captured),4)
        self.assertNotIn('executive_cards',data)
        self.assertFalse(any('core_financialtransaction' in x['sql'].lower() for x in captured))
        self.client.force_login(User.objects.get(username='light-account'))
        page=self.client.get(reverse('branch_live_dashboard'))
        # The script definition retains the string; the actual serialized data must not be present.
        self.assertNotContains(page,'id="cmdExecutiveCardsData"')
        self.assertContains(page,'data-note-account=')
        self.assertNotIn('revenue_today',self.client.get('/api/live/').json())

    def test_manager_reports_searches_archive_and_paginates(self):
        from core.models import DailyReport
        old_user=User.objects.get(username='synthetic-staff')
        old_user.first_name='نمونهقدیمی';old_user.save(update_fields=['first_name'])
        old=DailyReport.objects.create(user=old_user,text='گزارش بسیار قدیمی',process_status='processed')
        recent=User.objects.get(username='peer-account')
        DailyReport.objects.bulk_create([DailyReport(user=recent,text='recent synthetic report',process_status='pending') for _ in range(205)])
        self.client.force_login(User.objects.get(username='light-account'))
        page=self.client.get(reverse('report_list'))
        self.assertEqual(len(page.context['report_page'].object_list),30)
        self.assertEqual(page.context['report_page'].paginator.count,206)
        match=self.client.get(reverse('report_list'),{'q':'نمونهقدیمی','status':'processed'})
        self.assertEqual(match.context['report_page'].paginator.count,1)
        self.assertContains(match, f'/reports/{old.pk}/')
        no_match=self.client.get(reverse('report_list'),{'q':'no-match-expected'})
        self.assertEqual(no_match.context['report_page'].paginator.count,0)
        self.assertContains(no_match,'name="q"')
        self.client.force_login(User.objects.get(username='peer-account'))
        legacy=self.client.get(reverse('report_list'))
        self.assertIsNone(legacy.context.get('report_page'))
        self.assertEqual(len(legacy.context['reports']),200)
