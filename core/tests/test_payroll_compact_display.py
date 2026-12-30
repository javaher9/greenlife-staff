from datetime import date
from decimal import Decimal
from html.parser import HTMLParser
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils.http import urlencode
from core.models import Branch, PayrollSnapshot
from core.templatetags.payroll_display import payroll_amount

class PayrollPresentationTests(SimpleTestCase):
    def test_exact_and_compact_distinct(self):
        for amount, millions, rial in [
            ('0','0','0'),('0.1','<0.01','1'),('-0.1','−<0.01','-1'),
            ('12345678.9','12.35','123,456,789'),('-1250000','-1.25','-12,500,000'),
            ('1500000','1.5','15,000,000'),('0.0123','<0.01','0.123'),
            (None,'—','—'),('','—','—'),('NaN','—','—')]:
            self.assertEqual(payroll_amount(amount,'million'),millions)
            self.assertEqual(payroll_amount(amount,'rial'),rial)

class PageState(HTMLParser):
    def __init__(self):
        super().__init__();self.settings_open=[];self.employee_links=[];self.links=[]
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=='details' and attrs.get('class')=='payroll-settings':
            self.settings_open.append('open' in attrs)
        if tag=='a':
            href=attrs.get('href','');self.links.append(href)
            if '/payroll/review/employee/' in href:self.employee_links.append(href)

@override_settings(PAYROLL_MANAGE_USERNAMES={'synthetic-payroll-manager'},PAYROLL_OWNER_USERNAMES=set(),PAYROLL_VIEW_USERNAMES={'synthetic-payroll-viewer'},PAYROLL_BANK_EXPORT_USERNAMES=set())
class PayrollCompactPageTests(TestCase):
    def setUp(self):
        self.manager=User.objects.create_user('synthetic-payroll-manager')
        self.viewer=User.objects.create_user('synthetic-payroll-viewer')
        self.branch=Branch.objects.create(name='Synthetic branch')
        self.other=Branch.objects.create(name='Synthetic other branch')
        self.people=[]
        for i in range(23):
            u=User.objects.create_user('synthetic-worker-'+str(i),first_name='Synthetic',last_name=str(i))
            p=u.profile;p.branch=self.branch;p.role='employee';p.save()
            self.people.append(p)
            PayrollSnapshot.objects.create(profile=p,month_start=date(2026,12,22),net_salary_toman=Decimal('0.1') if i==0 else Decimal('1234567.9'),closed_by=self.manager)
        other=User.objects.create_user('synthetic-other-worker');other.profile.branch=self.other;other.profile.save()
        self.client.force_login(self.manager)
        self.url=reverse('payroll_review')
        self.query={'period':'1405-10','branch':self.branch.pk,'role':'employee','group':'branch','payment':'unknown'}
    def read(self,**params):
        r=self.client.get(self.url,{**self.query,**params})
        p=PageState();p.feed(r.content.decode());return r,p
    def test_all_rows_default_closed_settings_and_unit(self):
        r,p=self.read()
        self.assertEqual(r.status_code,200);self.assertEqual(len(p.employee_links),23)
        self.assertEqual(p.settings_open,[False]);self.assertContains(r,'میلیون تومان')
        self.assertContains(r,'گرفتن خروجی');self.assertContains(r,'خروجی بانک غیرفعال')
        self.assertContains(r,'payroll-fit-million');self.assertContains(r,'<td class="payroll-row-index">23</td>',html=True);self.assertContains(r,'payroll-wide-toggle');self.assertContains(r,'<summary><strong>تنظیمات حقوق</strong></summary>',html=True);self.assertContains(r,'payroll-effective-version');self.assertContains(r,'payroll-head-break');self.assertContains(r,'payroll-value');self.assertContains(r,'&lt;0.01')
        self.assertContains(r,'1.23')
        self.assertNotContains(r,'بانک سرمایه (TXT+PDF)')
        self.assertTrue(all('branch='+str(self.branch.pk) in href for href in p.employee_links))
        self.assertTrue(any('jy=1405' in h and 'jm=9' in h and 'group=branch' in h for h in p.links))
        self.assertTrue(any('jy=1405' in h and 'jm=11' in h and 'group=branch' in h for h in p.links))
        r,p=self.read(unit='rial')
        self.assertContains(r,'12,345,679')
        self.assertContains(r,'>1</bdi>',html=False);self.assertContains(r,'payroll-exact-rial')
        self.assertEqual(len(p.employee_links),23)
        self.assertTrue(all('unit=rial' in href for href in p.employee_links))
        self.assertEqual(PayrollSnapshot.objects.filter(profile__in=self.people).count(),23)
        self.assertEqual(PayrollSnapshot.objects.get(profile=self.people[0]).net_salary_toman,Decimal('0.1'))
    def test_effective_version_date_is_jalali_inside_settings_only(self):
        from core.payroll_review_models import PayrollReviewVersion
        PayrollReviewVersion.objects.create(effective_month=date(2026,12,22),values={},created_by=self.manager)
        r,p=self.read()
        self.assertEqual(p.settings_open,[False])
        self.assertContains(r,'<summary><strong>تنظیمات حقوق</strong></summary>',html=True)
        self.assertContains(r,'تاریخ اثر نسخه تنظیمات: 1405/10/01')
        self.assertNotContains(r,'name="currency_entry_mode"')
        self.assertNotContains(r,'name="effective_month"')
        self.assertNotContains(r,'value="2026-12-22"')
        r,p=self.read(unit='rial')
        self.assertEqual(p.settings_open,[False])
        self.assertContains(r,'تاریخ اثر نسخه تنظیمات: 1405/10/01')
        self.assertContains(r,'name="currency_entry_mode"')
        self.assertContains(r,'value="1405/10/01"')
        self.assertNotContains(r,'value="2026-12-22"')

    def test_daily_attendance_and_evidence_render_jalali_and_keep_canonical(self):
        from core.models import Attendance
        from core.payroll_review_models import PayrollEvidenceReview
        person=self.people[0]
        PayrollSnapshot.objects.filter(profile=person).delete()
        Attendance.objects.create(user=person.user,branch=self.branch,date=date(2026,12,22))
        PayrollEvidenceReview.objects.create(profile=person,event_date=date(2026,12,23),kind='workday',decision='approved',value='regular',source_ref='synthetic-day',note='synthetic',reviewed_by=self.manager)
        detail=self.client.get(reverse('payroll_review_employee',args=[person.pk]),{'jy':1405,'jm':10})
        self.assertEqual(detail.status_code,200)
        self.assertContains(detail,'رسیدگی حضور و غیاب روزانه')
        self.assertContains(detail,'<td>1405/10/01</td>',html=True)
        self.assertContains(detail,'<td>1405/10/02</td>',html=True)
        self.assertNotContains(detail,'<td>2026-12-22</td>',html=True)
        self.assertNotContains(detail,'<td>2026-12-23</td>',html=True)
        self.assertEqual(Attendance.objects.get(user=person.user).date,date(2026,12,22))
        self.assertEqual(PayrollEvidenceReview.objects.get(profile=person).event_date,date(2026,12,23))

    def test_detail_back_and_view_only(self):
        self.client.force_login(self.viewer)
        r,p=self.read(unit='rial')
        self.assertNotContains(r,'گرفتن خروجی')
        self.assertNotContains(r,'ذخیره نسخه تنظیمات پیش‌نمایش')
        detail=self.client.get(p.employee_links[0])
        self.assertEqual(detail.status_code,200)
        self.assertContains(detail,'unit=rial')
        self.assertContains(detail,'branch='+str(self.branch.pk))
        self.assertEqual(self.client.post(self.url,self.query).status_code,403)
