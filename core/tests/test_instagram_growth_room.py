from datetime import datetime, timezone
import json
import os
import tempfile
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core.instagram_growth_room import GROWTH_HANDLES, growth_snapshot, growth_status
from core.models import EmployeeProfile


NOW = datetime(2026, 12, 12, 10, tzinfo=timezone.utc)
MAIN = '@greenlifeclinics'
SLIM = '@greenlifeclinics.slim'


class GrowthSnapshotTests(SimpleTestCase):
    def test_missing_report_does_not_turn_motor_on(self):
        with patch.dict(os.environ, {'GREENLIFE_IG_GROWTH_FILE': ''}):
            status = growth_status(MAIN, NOW, growth_snapshot(NOW))
        self.assertTrue(status['active'])
        self.assertFalse(status['running'])
        self.assertIsNone(status['report'])
        self.assertIsNone(growth_status('@other', NOW, {}))

    def test_report_allows_zero_but_not_missing_or_private_fields(self):
        payload = {
            MAIN: {
                'checked_at': '2026-12-12T08:00:00+00:00',
                'period_start': '2026-12-05',
                'period_end': '2026-12-11',
                'followers': 7,
                'views': 0,
                'reach': True,
                'interactions': -1,
                'unapproved_field': 'not exported',
            },
            SLIM: {
                'checked_at': '2026-12-01T08:00:00+00:00',
                'period_start': '2026-11-24',
                'period_end': '2026-11-30',
                'followers': 1,
            },
        }
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8') as source:
            json.dump(payload, source)
            source.flush()
            with patch.dict(os.environ, {'GREENLIFE_IG_GROWTH_FILE': source.name}):
                reports = growth_snapshot(NOW)
        self.assertEqual(reports[MAIN]['stats'], {'فالوور': 7, 'بازدید': 0})
        self.assertTrue(growth_status(MAIN, NOW, reports)['running'])
        self.assertFalse(growth_status(SLIM, NOW, reports)['running'])
        self.assertTrue(growth_status(MAIN, datetime(2026, 12, 18, tzinfo=timezone.utc), reports)['active'])
        self.assertFalse(growth_status(MAIN, datetime(2026, 12, 18, tzinfo=timezone.utc), {})['running'])
        self.assertEqual(growth_status('@GreenLifeClinics', NOW, reports), growth_status(MAIN, NOW, reports))


class GrowthRoomTests(TestCase):
    @patch('core.animated_agents.growth_snapshot', return_value={})
    @patch('core.animated_agents.timezone.localtime', return_value=NOW)
    def test_admin_pilot_indicators_and_detail_match(self, localtime, snapshot):
        user = User.objects.create_user('growth-room-admin-test')
        EmployeeProfile.objects.update_or_create(user=user, defaults={'role': 'admin', 'is_active': True})
        self.client.force_login(user)
        url = reverse('animated_agents')
        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['instagramIntelligence']['profile']['total'], 8)
        growth = {item['name']: item['growth'] for group in response.json()['groups']
                  for item in group['items'] if 'growth' in item}
        self.assertEqual({handle.casefold() for handle in growth}, GROWTH_HANDLES)
        self.assertTrue(all(item['active'] and not item['running'] for item in growth.values()))
        main_handle = next(handle for handle in growth if handle.casefold() == MAIN)
        detail = self.client.get(url, {'source': main_handle}).json()['growth']
        self.assertIsNone(detail['report'])
        self.assertEqual(growth[main_handle], {k: v for k, v in detail.items() if k != 'report'})


class InstagramIntelligenceTests(SimpleTestCase):
    def test_evidence_validation_and_freshness(self):
        from core.instagram_intelligence import intelligence_snapshot

        checked = '2026-12-12T08:00:00+00:00'
        valid = {
            'handle': '@external.example', 'title': 'Evidence',
            'summary': 'Observation', 'url': 'https://www.instagram.com/reel/example/',
            'published_at': '2026-12-11T08:00:00+00:00',
            'views': 0, 'likes': True,
        }
        payload = {
            'competitors': {'checked_at': checked, 'items': [
                valid, valid, dict(valid, url='https://evil.example/p/abc/'),
                dict(valid, handle=MAIN, url='https://www.instagram.com/p/own/'),
            ]},
            'trends': {'checked_at': checked, 'items': [
                valid, dict(valid, published_at='2026-11-01T08:00:00+00:00',
                            url='https://www.instagram.com/p/old/'),
            ]},
            'ideas': {'checked_at': '2026-12-01T08:00:00+00:00', 'items': [
                dict(valid, handle=MAIN, cta='Ask a question'),
                dict(valid, handle='@other', cta='Invalid account'),
            ]},
            'own_reels': {'checked_at': checked, 'items': [
                dict(valid, handle=MAIN), valid,
            ]},
        }
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8') as source:
            json.dump(payload, source)
            source.flush()
            with patch.dict(os.environ, {'GREENLIFE_IG_INTELLIGENCE_FILE': source.name}):
                result = intelligence_snapshot(NOW, {})
        self.assertEqual(result['competitors']['state'], 'fresh')
        self.assertEqual(len(result['competitors']['items']), 1)
        self.assertEqual(result['competitors']['items'][0]['stats'], {'بازدید': 0})
        self.assertEqual(len(result['trends']['items']), 1)
        self.assertEqual(result['ideas']['state'], 'stale')
        self.assertEqual(len(result['ideas']['items']), 1)
        self.assertEqual(len(result['own_reels']['items']), 1)
        self.assertEqual(result['profile']['fresh_count'], 0)
        self.assertEqual(result['profile']['total'], 8)

    def test_missing_report_is_explicit(self):
        from core.instagram_intelligence import intelligence_snapshot

        with patch.dict(os.environ, {'GREENLIFE_IG_INTELLIGENCE_FILE': '/nonexistent/report'}):
            result = intelligence_snapshot(NOW, {})
        for kind in ('competitors', 'trends', 'ideas', 'own_reels'):
            self.assertEqual(result[kind]['state'], 'missing')
            self.assertEqual(result[kind]['items'], [])
