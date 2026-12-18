from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from core.instagram_comment_campaign import (
    PILOT_KEY, PILOT_QUERY, conversion_snapshot, is_define_pilot, pilot_form_url,
)
from core.instagram_views import _instagram_source_profile
from core.models import EmployeeProfile, ReferralLead


class CampaignScopeTests(SimpleTestCase):
    def test_only_explicit_main_organic_campaign(self):
        factory = RequestFactory()
        for query, advertising, expected in (
            (PILOT_QUERY, False, True),
            (PILOT_QUERY, True, False),
            ('?source=greenlife_camp&campaign=define-comment', False, False),
            ('?source=greenlifeclinics', False, False),
            ('?source=greenlifeclinics&campaign=unknown', False, False),
        ):
            self.assertEqual(
                is_define_pilot(factory.get('/' + query), advertising=advertising), expected,
            )


class DefinePilotTests(TestCase):
    def setUp(self):
        self.url = pilot_form_url()
        self.form_data = {'full_name': 'Campaign test', 'phone': '09120000021'}

    def test_form_requires_opt_in_and_saves_once_with_canonical_attribution(self):
        with patch('core.instagram_views._assign_instagram_lead') as route:
            page = self.client.get(self.url)
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, 'درخواست مشاوره دیفاین')
            self.assertContains(page, 'name="consent"')
            denied = self.client.post(self.url, self.form_data)
            self.assertFalse(denied.context['completed'])
            self.assertFalse(ReferralLead.objects.exists())
            route.assert_not_called()

            result = self.client.post(self.url + '&utm_medium=dm', dict(self.form_data, consent='on'))
            self.assertTrue(result.context['completed'])
            lead = ReferralLead.objects.get()
            self.assertTrue(lead.source_url.endswith(self.url))
            self.assertIn(PILOT_KEY, lead.notes)
            self.assertEqual(lead.interested_service, 'مشاوره دیفاین')
            self.assertEqual(route.call_count, 1)

            repeat = self.client.post(self.url, dict(self.form_data, consent='on'))
            self.assertFalse(repeat.context['completed'])
            self.assertEqual(ReferralLead.objects.count(), 1)
            self.assertEqual(route.call_count, 1)

    def test_dashboard_counts_only_campaign_and_survives_notes_edits(self):
        source = _instagram_source_profile()
        lead = ReferralLead.objects.create(
            referrer=source, full_name='Campaign test', phone='09120000022',
            source='link', source_url='https://example.test' + self.url, notes=PILOT_KEY,
        )
        ReferralLead.objects.create(
            referrer=source, full_name='Other test', phone='09120000023',
            source='link', source_url='https://example.test' + reverse('instagram_lead'),
            notes=PILOT_KEY, status='won',
        )
        ReferralLead.objects.filter(pk=lead.pk).update(notes='updated', status='won')
        stats = conversion_snapshot(ReferralLead.objects.all())['stats']
        self.assertEqual(stats['لید ثبت‌شده'], 1)
        self.assertEqual(stats['لید با وضعیت فروش موفق'], 1)
        self.assertEqual(stats['لید دارای نوبت ثبت‌شده'], 0)
        self.assertEqual(stats['لید دارای مراجعه'], 0)

    def test_executive_main_account_detail_exposes_aggregate_only(self):
        user = User.objects.create_user('define-pilot-admin')
        EmployeeProfile.objects.update_or_create(user=user, defaults={'role': 'admin', 'is_active': True})
        self.client.force_login(user)
        room = reverse('animated_agents')
        groups = self.client.get(room, {'format': 'json'}).json()['groups']
        name = next(item['name'] for group in groups for item in group['items']
                    if item['name'].casefold() == '@greenlifeclinics')
        response = self.client.get(room, {'source': name})
        self.assertEqual(response.status_code, 200)
        campaign = response.json()['comment_campaign']
        self.assertEqual(campaign['form_url'], self.url)
        self.assertEqual(campaign['stats']['لید ثبت‌شده'], 0)
        slim = self.client.get(room, {'source': '@greenlifeclinics.slim'})
        self.assertNotIn('comment_campaign', slim.json())
