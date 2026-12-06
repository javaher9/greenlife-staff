import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

from core.instagram_room_insights import account_insights, read_snapshot


class InstagramRoomInsightsTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)

    def read(self, entry):
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8') as file:
            json.dump({'@GreenLifeClinics': entry}, file)
            file.flush()
            with patch.dict(os.environ, {'GREENLIFE_IG_INSIGHTS_FILE': file.name}):
                return account_insights('greenlifeclinics', read_snapshot(self.now))

    def entry(self):
        return dict(checked_at=self.now.isoformat(),
                    since=(self.now-timedelta(days=9)).isoformat(),
                    until=(self.now-timedelta(days=2)).isoformat())

    def test_missing_is_not_zero_and_secrets_are_not_exposed(self):
        data = self.read(dict(self.entry(), followers=0, views=123, follows=True,
                              unfollows=-5, access_token='must-not-leak'))
        self.assertEqual(data['metrics']['followers'], 0)
        self.assertEqual(data['metrics']['views'], 123)
        self.assertIsNone(data['metrics']['follows'])
        self.assertIsNone(data['metrics']['unfollows'])
        self.assertNotIn('must-not-leak', str(data))
        self.assertIsNone(data['metrics']['story_views'])

    def test_stale_and_wrong_account(self):
        data = self.read(dict(self.entry(), checked_at=(self.now-timedelta(hours=3)).isoformat()))
        self.assertTrue(data['stale'])
        self.assertIsNone(account_insights('other', {})['checked_at'])

    def test_future_timestamp_is_rejected(self):
        data = self.read(dict(self.entry(), checked_at=(self.now+timedelta(days=1)).isoformat(), views=2))
        self.assertIsNone(data['metrics']['views'])
