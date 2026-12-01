import hashlib
import json
from copy import deepcopy
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from core.instagram_dm_leads import callback_phone, dm_proof_key, process_dm_delivery
from core.models import InstagramIntegrationSettings, InstagramWebhookEvent, ReferralLead


class InstagramDmLeadTests(TestCase):
    def setUp(self):
        self.config = InstagramIntegrationSettings(
            is_enabled=True, instagram_user_id='100', username='greenlifeclinics',
            app_id='app', app_secret_cipher='test',
        )
        self.payload = {'object': 'instagram', 'entry': [{'id': '100', 'messaging': [{
            'sender': {'id': '999'}, 'recipient': {'id': '100'}, 'timestamp': 1234,
            'message': {'mid': 'mid1', 'text': 'سلام، لطفاً با من تماس بگیرید: ۰۹۱۲۱۲۳۴۵۶۷'},
        }]}]}

    def deliver(self, payload):
        key = hashlib.sha256(json.dumps(payload).encode()).hexdigest()
        event, _ = InstagramWebhookEvent.objects.get_or_create(event_hash=key, defaults={'payload': payload})
        process_dm_delivery(event, self.config)
        event.refresh_from_db()
        return event.status

    @patch('core.sms_event_hooks.schedule_sms_event')
    @patch('core.instagram_dm_leads.assign_social_lead')
    def test_qualified_message_routes_once_even_when_rebatched(self, assign, sms):
        self.assertEqual(self.deliver(self.payload), 'processed')
        self.deliver(self.payload)
        self.payload['entry'][0]['time'] = 1235
        self.deliver(self.payload)
        lead = ReferralLead.objects.get()
        self.assertEqual(lead.phone, '09121234567')
        self.assertIn('[instagram_page:greenlifeclinics]', lead.notes)
        assign.assert_called_once()
        sms.assert_not_called()

    def test_only_legitimate_callback_requests(self):
        for text in ('تماس نگیرید 09121234567', '09121234567', 'قیمت چنده؟',
                     "don't call me +12125550123", 'call me +12125550123 or +12125550121',
                     'call me +0000000000'):
            with self.subTest(text=text):
                self.assertFalse(callback_phone(text))
        self.assertEqual(callback_phone('Please call me back +1 212 555 0123'), '+12125550123')
        self.assertEqual(callback_phone('لطفاً برای مشاوره با من تماس بگیرید 09121234567'), '09121234567')

    def test_unrelated_account_echo_and_unconfigured(self):
        for attr, value in [('sender', {'id': '100'}), ('recipient', {'id': '101'}),
                            ('message', dict(self.payload['entry'][0]['messaging'][0]['message'], is_echo=True))]:
            payload = deepcopy(self.payload)
            payload['entry'][0]['messaging'][0][attr] = value
            self.assertEqual(self.deliver(payload), 'ignored')
        self.config.is_enabled = False
        self.assertEqual(self.deliver(self.payload), 'ignored')
        self.assertFalse(ReferralLead.objects.exists())

    @patch('core.instagram_dm_leads.assign_social_lead')
    def test_existing_recent_lead_keeps_owner_and_source(self, assign):
        self.deliver(self.payload)
        self.payload['entry'][0]['messaging'][0]['message']['mid'] = 'another request'
        self.assertEqual(self.deliver(self.payload), 'processed')
        self.assertEqual(ReferralLead.objects.count(), 1)
        assign.assert_called_once()

    @patch('core.instagram_dm_leads.assign_social_lead', side_effect=RuntimeError('routing interrupted'))
    def test_failed_routing_can_be_retried(self, assign):
        with self.assertRaises(RuntimeError):
            self.deliver(self.payload)
        self.assertFalse(ReferralLead.objects.exists())
        assign.side_effect = None
        self.assertEqual(self.deliver(self.payload), 'processed')

    def test_real_inbound_message_with_no_lead_updates_only_verified_timestamp(self):
        item = self.payload['entry'][0]['messaging'][0]
        item['timestamp'] = int(timezone.now().timestamp() * 1000)
        item['message']['text'] = 'سلام'
        self.assertEqual(self.deliver(self.payload), 'processed')
        proof = InstagramWebhookEvent.objects.get(event_hash=dm_proof_key('100'))
        seen_at = proof.processed_at
        self.assertTrue(seen_at)
        item['timestamp'] -= 10000
        self.deliver(self.payload)
        proof.refresh_from_db()
        self.assertEqual(proof.processed_at, seen_at)
        self.assertFalse(ReferralLead.objects.exists())
