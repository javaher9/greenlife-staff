import json
from datetime import timedelta
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from core.instagram_room_health import health_snapshot, instagram_badge
from core.instagram_room_receipt import CONTEXT, OWN_HANDLES, decode_receipt, ingest
from core.models import InstagramRoomSnapshot


class ReceiptSignatureTests(SimpleTestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.now = timezone.now()
        self.accounts = dict.fromkeys(OWN_HANDLES, 'read_ok')

    def make_receipt(self, stamp, accounts):
        body = json.dumps(dict(checked_at=stamp.isoformat(), accounts=accounts)).encode()
        return body, self.key.sign(CONTEXT + body).hex()

    def test_signature_clock_roster_and_data_boundary(self):
        body, sig = self.make_receipt(self.now, self.accounts)
        pub = self.key.public_key().public_bytes_raw()
        self.assertEqual(decode_receipt(body, sig, self.now, pub), (self.now, self.accounts))
        with self.assertRaises(InvalidSignature):
            decode_receipt(body + b' ', sig, self.now, pub)
        for stamp, accounts in [
            (self.now - timedelta(minutes=6), self.accounts),
            (self.now + timedelta(minutes=2), self.accounts),
            (self.now, {**self.accounts, 'unknown': 'read_ok'}),
            (self.now, {**self.accounts, 'greenlifeclinics': {'message': 'unexpected'}}),
        ]:
            with self.assertRaises(ValueError):
                decode_receipt(*self.make_receipt(stamp, accounts), self.now, pub)

    def test_unsigned_request_is_rejected_before_database(self):
        url = reverse('instagram_room_receipt')
        self.assertEqual(ingest(RequestFactory().post(url, '{}', content_type='application/json')).status_code, 403)
        self.assertEqual(ingest(RequestFactory().get(url)).status_code, 405)


class ReceiptIntegrationTests(TestCase):
    def test_receipt_update_never_rolls_back_and_badge_expires(self):
        url = reverse('instagram_room_receipt')
        stamp = timezone.now()
        accounts = dict.fromkeys(OWN_HANDLES, 'read_ok')
        stale_accounts = dict.fromkeys(OWN_HANDLES, 'auth_failed')
        for t, a in [(stamp, accounts), (stamp - timedelta(seconds=1), stale_accounts)]:
            with patch('core.instagram_room_receipt.decode_receipt', return_value=(t, a)):
                self.assertEqual(self.client.post(url, '{}', content_type='application/json',
                                                 headers={'X-Greenlife-Room-Signature': 'a' * 128}).status_code, 200)
        self.assertEqual(InstagramRoomSnapshot.objects.get(pk=1).accounts, accounts)
        self.assertEqual(instagram_badge('@greenlifeclinics.tr', health_snapshot(stamp))['health'], 'healthy')
        self.assertEqual(instagram_badge('@greenlifeclinics.tr', health_snapshot(stamp + timedelta(minutes=36)))['health'], 'stale')
