import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from core.instagram_room_health import _file_snapshot, instagram_badge


class InstagramRoomHealthTests(TestCase):
    def test_fresh_verified_failure_stale_and_unknown_are_distinct(self):
        now = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'health.json'
            def record(age, result):
                return dict(checked_at=(now - timedelta(minutes=age)).isoformat(), result=result)
            path.write_text(json.dumps({
                '@Greenlifeclinics': record(1, 'read_ok'),
                'greenlifeclinics.tr': record(38, 'read_ok'),
                'greenlifeclinics.slim': record(3, 'auth_failed'),
                'greenlife.cafe': record(-3, 'read_ok'),
                'greenlife.camp': 'invalid',
            }))
            with patch.dict(os.environ, {'GREENLIFE_IG_HEALTH_FILE': str(path)}):
                data = _file_snapshot(now)
            self.assertEqual(instagram_badge('@greenlifeclinics', data)['health'], 'healthy')
            self.assertEqual(instagram_badge('@greenlifeclinics.tr', data)['health'], 'stale')
            self.assertEqual(instagram_badge('@greenlifeclinics.slim', data)['health'], 'unknown')
            self.assertEqual(instagram_badge('@greenlife.camp', data)['health'], 'unknown')
            self.assertEqual(instagram_badge('@greenlife.cafe', data, 'حساب پیکربندی‌شده')['health'], 'unknown')

    def test_missing_snapshot_is_not_reported_as_a_failed_connection(self):
        with patch.dict(os.environ, {'GREENLIFE_IG_HEALTH_FILE': '/not-a-real-path/ig-status'}):
            self.assertEqual(_file_snapshot(datetime.now(timezone.utc)), {})
