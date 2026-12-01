from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.jalali import format_jalali
from core.models import Branch, EmployeeProfile, ReferralLead, ReferralProfile, VisitAppointment
from core.website_article_report import article_catalog, source_article_id


class WebsiteArticleReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.manager = users.objects.create_user('article-report-manager')
        cls.manager.profile.role = 'manager'
        cls.manager.profile.save(update_fields=['role'])
        cls.agent = users.objects.create_user('article-report-agent')
        cls.agent.profile.role = 'call_center'
        cls.agent.profile.save(update_fields=['role'])
        cls.site_referrer = ReferralProfile.objects.create(
            user=users.objects.create_user('lead-source-website'), referral_code='QAREPORT',
        )
        cls.other_referrer = ReferralProfile.objects.create(
            user=users.objects.create_user('article-report-external'), referral_code='QAEXT',
        )
        cls.branch = Branch.objects.create(name='شعبهٔ آزمایش گزارش')
        cls.day = timezone.localdate() - timedelta(days=1)
        cls.day_start = timezone.make_aware(datetime.combine(cls.day, time.min))
        cls.articles, cls.paths = article_catalog()
        cls.slim_url = cls.articles[16115]['url']
        cls.injection_url = cls.articles[24904]['url']

    def setUp(self):
        self.url = reverse('management_website_articles')
        self.client.force_login(self.manager)

    def lead(self, last_digits, source_url, when=None, referrer=None, note='ورودی فرم مشاوره وب‌سایت | آزمون'):
        row = ReferralLead.objects.create(
            referrer=referrer or self.site_referrer, phone=f'0900010{last_digits:04d}',
            full_name='نام خصوصی نمونه', notes=note, source='link', source_url=source_url,
        )
        ReferralLead.objects.filter(pk=row.pk).update(created_at=when or self.day_start)
        return row

    def appointment(self, lead, minute, status):
        return VisitAppointment.objects.create(
            lead=lead, branch=self.branch, full_name=lead.full_name, phone=lead.phone,
            appointment_date=self.day + timedelta(days=2), appointment_time=time(10 + minute // 60, minute % 60), status=status,
        )

    def test_scope_deduplication_and_time_boundaries(self):
        slim = self.lead(1, self.slim_url.lower() + '?utm_source=test')
        self.appointment(slim, 0, 'booked')
        self.appointment(slim, 15, 'completed')
        repeat = self.lead(2, 'https://www.greenlifeclinics.com/?p=16115')
        self.appointment(repeat, 30, 'cancelled')
        self.appointment(repeat, 45, 'no_show')
        self.lead(3, self.injection_url)
        past = self.lead(4, self.injection_url, when=self.day_start - timedelta(microseconds=1))
        self.appointment(past, 60, 'arrived')
        self.lead(5, self.injection_url, when=self.day_start + timedelta(days=1))
        other = self.lead(6, 'https://greenlifeclinics.com/')
        self.appointment(other, 75, 'arrived')
        self.lead(7, self.slim_url, referrer=self.other_referrer)
        self.lead(8, self.slim_url, note='ورودی فرم دیگری برای سایت')

        day = format_jalali(self.day, persian_digits=False)
        page = self.client.get(self.url, {'from': day, 'to': day})
        self.assertEqual(page.status_code, 200)
        self.assertEqual((page.context['total_requests'], page.context['total_booked']), (3, 1))
        self.assertEqual((page.context['other_requests'], page.context['other_booked']), (1, 1))
        self.assertEqual(
            [(row['url'], row['requests'], row['booked'], row['rate']) for row in page.context['rows']],
            [(self.slim_url, 2, 1, 50.0), (self.injection_url, 1, 0, 0.0)],
        )
        self.assertNotContains(page, slim.phone)
        self.assertNotContains(page, slim.full_name)
        self.assertIn('no-store', page['Cache-Control'])

    def test_access_and_navigation(self):
        landing = self.client.get(reverse('lead_management_dashboard'))
        self.assertContains(landing, self.url)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.agent)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.manager)
        EmployeeProfile.objects.filter(user=self.manager).update(is_active=False)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_limits_and_empty_report(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_requests'], 0)
        self.assertIsNone(response.context['total_rate'])
        self.assertEqual(len(response.context['rows']), 2)
        self.assertEqual(self.client.get(self.url, {'from': '1405/40/01'}).status_code, 400)
        too_old = format_jalali(self.day - timedelta(days=400), persian_digits=False)
        self.assertEqual(self.client.get(self.url, {'from': too_old}).status_code, 400)
        self.assertEqual(self.client.post(self.url).status_code, 405)

    def test_known_paths_are_strictly_matched(self):
        known = self.injection_url.replace('/%D8', '/%d8', 1)
        self.assertEqual(source_article_id(known + '?a=1#section', self.articles, self.paths), 24904)
        self.assertIsNone(source_article_id(known.replace('greenlifeclinics.com', 'other.example'), self.articles, self.paths))
        self.assertIsNone(source_article_id('https://greenlifeclinics.com/?p=999999', self.articles, self.paths))
