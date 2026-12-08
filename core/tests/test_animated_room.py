from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from core.animated_agents import room_connections
from core.animated_channel_details import SITES
from core.models import ApiServerSettings, EmployeeProfile, SmsMessageLog, WebsiteLeadIntegrationSettings, WhatsAppNumber


class AnimatedRoomTests(TestCase):
    @patch('core.animated_agents.room_connections', return_value={})
    @patch('core.animated_agents.timezone.localtime')
    def test_website_seo_motors_follow_their_own_campaign_dates(self, localtime, _connections):
        user = User.objects.create_user('agent-room-seo-test')
        EmployeeProfile.objects.update_or_create(user=user, defaults={'role': 'admin', 'is_active': True})
        self.client.force_login(user)
        url = reverse('animated_agents')
        domain = 'greenlifeclinics.com'

        localtime.return_value = datetime(2026, 12, 8, 20, 30, tzinfo=timezone.utc)
        groups = self.client.get(url, {'format': 'json'}).json()['groups']
        web_items = groups[0]['items']
        self.assertEqual({item['name'] for item in web_items if 'seo' in item}, set(SITES))
        self.assertEqual([item['name'] for item in web_items if item.get('seo', {}).get('active')], [domain])
        website = next(item for item in web_items if item['name'] == domain)
        self.assertFalse(website['on'])
        self.assertEqual(website['seo'], self.client.get(url, {'source': domain}).json()['seo'])

        localtime.return_value = datetime(2027, 1, 7, 20, 29, tzinfo=timezone.utc)
        self.assertTrue(self.client.get(url, {'source': domain}).json()['seo']['active'])
        localtime.return_value += timedelta(minutes=1)
        self.assertFalse(self.client.get(url, {'source': domain}).json()['seo']['active'])

    @patch('core.animated_agents.timezone.localtime', return_value=datetime(2026, 12, 2, tzinfo=timezone.utc))
    def test_management_view_and_connection_states(self, _localtime):
        url = reverse('animated_agents')
        self.assertEqual(self.client.get(url).status_code, 302)
        user = User.objects.create_user('agent-room-test')
        profile, _ = EmployeeProfile.objects.update_or_create(user=user, defaults={'role':'call_center','is_active':True})
        self.client.force_login(user)
        self.assertEqual(self.client.get(url, {'format':'json'}).status_code, 403)
        profile.role = 'admin'
        profile.save()
        self.assertContains(self.client.get(url), 'ایجنتهای متحرک')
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

    @patch('core.animated_agents.health_snapshot', return_value={
        'greenlifeclinics': ('read_ok', '2026-12-06T12:00:00+00:00'),
        'greenlifeclinics.tr': ('stale', '2026-12-06T11:00:00+00:00'),
    })
    def test_instagram_health_renders_for_all_eight_pages(self, _snapshot):
        user = User.objects.create_user('agent-room-health-test')
        EmployeeProfile.objects.update_or_create(user=user, defaults={'role': 'admin', 'is_active': True})
        self.client.force_login(user)
        url = reverse('animated_agents')
        groups = self.client.get(url, {'format': 'json'}).json()['groups']
        items = next(g['items'] for g in groups if g['label'] == 'اینستاگرام')
        health = {item['name'].lower(): item['health'] for item in items}
        self.assertEqual(len(health), 8)
        self.assertEqual(health['@greenlifeclinics'], 'healthy')
        self.assertEqual(health['@greenlifeclinics.tr'], 'stale')
        self.assertEqual(health['@greenlifeclinics.slim'], 'unknown')
        detail = self.client.get(url, {'source': '@greenlifeclinics.tr'}).json()
        self.assertEqual(detail['health'], 'stale')
        self.assertIsNone(detail['crm'])

    def test_evidence_expires_and_configured_sms_requires_a_provider_receipt(self):
        now = datetime(2026, 12, 2, tzinfo=timezone.utc)
        ApiServerSettings.objects.create(pk=1, is_enabled=True, api_key_cipher='test')
        number = WhatsAppNumber.objects.create(label='test', phone_number='fixture', connection_status='connected')
        self.assertNotIn('واتساپ', room_connections(now))
        self.assertNotIn('پیامک', room_connections(now))
        number.last_webhook_at = now
        number.save()
        log = SmsMessageLog.objects.create(number='fixture', body='', status='accepted', provider_ids=['fixture'])
        SmsMessageLog.objects.filter(pk=log.pk).update(created_at=now)
        states = room_connections(now)
        self.assertEqual(states['پیامک'], 'ارسال پذیرفته‌شده')
        self.assertEqual(states['واتساپ'], 'رویداد دریافتی')
        self.assertEqual(states['greenlifeclinics.com'], 'آمار جست‌وجو')
        for channel in ('واتساپ', 'پیامک', 'یوتیوب', 'greenlifeclinics.com'):
            self.assertNotIn(channel, room_connections(now + timedelta(days=8)))
