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
        growth = {item['name']: item['growth'] for group in response.json()['groups']
                  for item in group['items'] if 'growth' in item}
        self.assertEqual({handle.casefold() for handle in growth}, GROWTH_HANDLES)
        self.assertTrue(all(item['active'] and not item['running'] for item in growth.values()))
        main_handle = next(handle for handle in growth if handle.casefold() == MAIN)
        detail = self.client.get(url, {'source': main_handle}).json()['growth']
        self.assertIsNone(detail['report'])
        self.assertEqual(growth[main_handle], {k: v for k, v in detail.items() if k != 'report'})
