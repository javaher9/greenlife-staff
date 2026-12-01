from datetime import timedelta

from django.contrib.auth.models import User
from django.utils.dateparse import parse_datetime
from core.animated_seo import CHECKED, seo_engine
from django.test import TestCase
from django.urls import reverse
from core.models import EmployeeProfile, WebsiteLeadIntegrationSettings


class AnimatedRoomTests(TestCase):
    def test_management_view_and_connection_states(self):
        url = reverse('animated_agents')
        self.assertEqual(self.client.get(url).status_code, 302)
        user = User.objects.create_user('agent-room-test')
        profile, _ = EmployeeProfile.objects.update_or_create(user=user, defaults={'role':'call_center','is_active':True})
        self.client.force_login(user)
        self.assertEqual(self.client.get(url, {'format':'json'}).status_code, 403)
        profile.role = 'admin'
        profile.save()
        self.assertContains(self.client.get(url), 'ایجنتهای متحرک')
        self.assertContains(self.client.get(url), 'موتور وب‌سایت و سئو')
        seo = self.client.get(url, {'format':'json'}).json()['seo']
        self.assertFalse(seo['directProviderRefresh'])
        self.assertEqual(len(seo['sites']), 5)
        def states():
            return {s['name']:s['on'] for g in self.client.get(url, {'format':'json'}).json()['groups'] for s in g['items']}
        self.assertTrue(states()['یوتیوب'])
        self.assertTrue(states()['تلگرام'])
        self.assertFalse(states()['لینکدین'])
        details = self.client.get(url, {'source':'تلگرام'}).json()
        self.assertEqual(details['url'], 'https://t.me/Greenlifeclinicsbot')
        self.assertEqual(details['crm']['today'], 0)
        self.assertEqual(self.client.get(url, {'source':'unknown'}).status_code, 404)
        self.assertFalse(states()['ورودی مشترک وب'])
        WebsiteLeadIntegrationSettings.objects.update_or_create(pk=1, defaults={'is_enabled':True,'api_key_cipher':'test'})
        self.assertTrue(states()['ورودی مشترک وب'])

    def test_seo_receipts_expire_and_do_not_claim_staff_connection(self):
        checked = parse_datetime(CHECKED)
        fresh = seo_engine(checked, True)
        self.assertTrue(fresh['staffLeadEnabled'])
        self.assertFalse(fresh['directProviderRefresh'])
        by_name = {p['name']: p for p in fresh['providers']}
        self.assertEqual(by_name['OpenSEO']['state'], 'setup')
        self.assertEqual(by_name['Ahrefs']['sites'], [])
        self.assertIn('Google Search Console', fresh['sites'][0]['providers'])
        self.assertIn('WPVibe', fresh['sites'][1]['pending'])
        stale = seo_engine(checked + timedelta(hours=25), False)
        self.assertTrue(all(p['state'] == 'stale' for p in stale['providers']))
        self.assertFalse(stale['sites'][0]['providers'])
