"""Verified Jalali navigation of complete reports; no financial mutations."""
from datetime import datetime, time
from decimal import Decimal
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from core.finance_reporting import period_navigation, resolve_reporting_scope, strict_jalali_date
from core.models import Branch, EmployeeProfile, FinancialTransaction


class FinanceConsoleNavigationTests(SimpleTestCase):
    def test_daily_crosses_nowruz(self):
        self.assertEqual(period_navigation('۱۴۰۴/۰۱/۰۱', 'today'),
                         {'previous': '1403/12/30', 'next': '1404/01/02'})
        self.assertEqual(period_navigation('1405/12/29', 'today')['next'], '1406/01/01')

    def test_month_crosses_year_and_clamps(self):
        self.assertEqual(period_navigation('1405/01/31', 'month'),
                         {'previous': '1404/12/29', 'next': '1405/02/31'})
        self.assertEqual(period_navigation('1405/06/31', 'month')['next'], '1405/07/30')

    def test_year_clamps_leap_esfand(self):
        self.assertEqual(period_navigation('1403/12/30', 'year')['next'], '1404/12/29')
        self.assertEqual(period_navigation('1403/12/30', 'year')['previous'], '1402/12/29')

    def test_invalid_or_legacy_periods_have_no_arrows(self):
        for value, period in [('1405/13/01','today'),('1405/12/30','month'),
                              ('1405/01/01','custom'),('1405/01/01','month_to_date'),
                              ('1405/01/01','previous_month'),('1405/01/01','week')]:
            with self.subTest(value=value, period=period):
                self.assertEqual(period_navigation(value, period), {'previous':'','next':''})

    def test_supported_year_bounds(self):
        self.assertEqual(period_navigation('1300/01/01','today')['previous'],'')
        self.assertEqual(period_navigation('1300/01/01','year')['previous'],'')
        self.assertEqual(period_navigation('1600/01/01','year')['next'],'')

    def test_actual_reporting_full_periods_unchanged(self):
        for mode, start, end in [('today','1405/06/31','1405/06/31'),
                                 ('month','1405/06/01','1405/06/31'),
                                 ('year','1405/01/01','1405/12/29')]:
            result=resolve_reporting_scope({'date':'1405/06/31','period':mode})
            self.assertTrue(result['valid'])
            self.assertEqual((result['start_date'],result['end_date']),(start,end))


class FinanceConsoleViewTests(TestCase):
    def setUp(self):
        self.branch=Branch.objects.create(name='نیاوران')
        self.other=Branch.objects.create(name='پونک')
        owner=User.objects.create_user('finance-console-admin')
        EmployeeProfile.objects.update_or_create(user=owner,defaults={'role':'admin','branch':self.branch,'is_active':True})
        self.client.force_login(owner)

    def receipt(self, day, amount, branch):
        return FinancialTransaction.objects.create(source='manual',entry_type='inc',
            review_status='approved',occurred_at=timezone.make_aware(datetime.combine(strict_jalali_date(day),time(12))),
            amount=Decimal(amount),branch=branch,payment_method='Pos S')

    def test_month_and_year_keys_full_scope_and_branch_preserved(self):
        self.receipt('1405/06/01',10000000,self.branch)
        self.receipt('1405/06/31',20000000,self.branch)
        self.receipt('1405/07/01',30000000,self.branch)
        self.receipt('1405/06/01',90000000,self.other)
        p={'date':'1405/06/10','period':'month','branch':self.branch.pk,'compare':'previous_period'}
        page=self.client.get('/finance/',p)
        self.assertEqual(page.status_code,200)
        self.assertContains(page,'class="fin-console-key active" aria-pressed="true">ماه</button>')
        self.assertContains(page,'name="date" value="1405/07/10"')
        self.assertContains(page,'name="date" value="1405/05/10"')
        self.assertEqual(page.context['finance_report']['total'],Decimal(30000000))
        year=self.client.get('/finance/',dict(p,period='year'))
        self.assertEqual(year.context['finance_report']['total'],Decimal(60000000))
        next_month=self.client.get('/finance/',dict(p,date='1405/07/10'))
        self.assertEqual(next_month.context['finance_report']['total'],Decimal(30000000))
        self.assertEqual(FinancialTransaction.objects.count(),4)

    def test_advanced_filters_still_render_and_invalid_date_disables_arrows(self):
        page=self.client.get('/finance/',{'date':'1405/13/01'})
        self.assertEqual(page.status_code,200)
        self.assertContains(page,'id="finance-period" name="period"')
        self.assertContains(page,'value="custom"')
        self.assertContains(page,'data-fin-step disabled',count=2)
        self.assertFalse(page.context['finance_report']['scope_valid'])

    def test_console_follows_kpi_plaques_and_precedes_breakdowns(self):
        page=self.client.get('/finance/',{'date':'1405/10/08'})
        self.assertEqual(page.status_code,200)
        html=page.content.decode()
        self.assertLess(html.index('class="fin44-kpis stats fin-kpis"'),html.index('id="finance-report-filters"'))
        self.assertLess(html.index('id="finance-report-filters"'),html.index('class="fin50-breakdowns"'))
