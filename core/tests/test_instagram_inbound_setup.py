from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.animated_agents import room_connections
from core.credential_security import encrypt_secret
from core.instagram_dm_leads import dm_proof_key
from core.models import InstagramIntegrationSettings, InstagramWebhookEvent


class InboundSetupTests(TestCase):
    def setUp(self):
        self.url = reverse('instagram_settings')
        self.manager = get_user_model().objects.create_superuser('executive', password='sample')
        self.client.force_login(self.manager)
        self.config = InstagramIntegrationSettings.objects.create(
            pk=1, app_id='123456', is_enabled=True,
            app_secret_cipher=encrypt_secret('app-secret-test'),
            verify_token_cipher=encrypt_secret('test-webhook-token'),
        )
        self.form = {'action': 'bind_inbound', 'page': 'greenlife_cafe', 'instagram_user_id': '12345678901'}

    def test_bind_and_light_only_on_signed_receipt(self):
        self.client.post(self.url, self.form, secure=True)
        self.config.refresh_from_db()
        self.assertFalse(self.config.is_connected)
        self.assertEqual(self.config.username, 'Greenlife.cafe')
        self.assertNotIn('@Greenlife.cafe', room_connections(timezone.now()))
        self.assertContains(self.client.get(self.url, secure=True), 'در انتظار اولین پیام')
        InstagramWebhookEvent.objects.create(event_hash=dm_proof_key(self.form['instagram_user_id']),
                                            status='processed', processed_at=timezone.now())
        self.assertEqual(room_connections(timezone.now())['@Greenlife.cafe'], 'دایرکت دریافتی')
        self.assertNotIn('@Greenlifeclinics', room_connections(timezone.now()))
        self.assertContains(self.client.get(self.url, secure=True), 'آخرین پیام ورودی')
        self.client.post(self.url, dict(self.form, page='greenlifeclinics'), secure=True)
        self.config.refresh_from_db()
        self.assertEqual(self.config.username, 'Greenlife.cafe')

    def test_cannot_replace_oauth_binding(self):
        self.config.access_token_cipher = encrypt_secret('oauth-test')
        self.config.instagram_user_id = '1000000'
        self.config.username = 'Greenlifeclinics'
        self.config.save()
        self.client.post(self.url, self.form, secure=True)
        self.config.refresh_from_db()
        self.assertEqual(self.config.instagram_user_id, '1000000')

    def test_token_requires_explicit_manager_https_post(self):
        self.assertNotContains(self.client.get(self.url, secure=True), 'test-webhook-token')
        form = {'action': 'show_verify_token'}
        self.assertEqual(self.client.post(self.url, form).status_code, 302)
        r = self.client.post(self.url, form, secure=True)
        self.assertContains(r, 'test-webhook-token')
        self.assertNotContains(r, 'app-secret-test')
        self.assertIn('no-store', r['Cache-Control'])
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.manager)
        self.assertEqual(client.post(self.url, form, secure=True).status_code, 302)
        client.logout()
        self.assertNotEqual(client.post(self.url, form, secure=True).status_code, 200)

    def test_real_signature_covers_inbound_lead_and_channel_state(self):
        import hashlib
        import hmac
        import json
        from core.models import ReferralLead

        self.config.is_enabled = False
        self.config.save(update_fields=['is_enabled'])
        self.client.post(self.url, self.form, secure=True)
        account = self.form['instagram_user_id']
        message = {
            'sender': {'id': '99999'}, 'recipient': {'id': account},
            'timestamp': int(timezone.now().timestamp() * 1000),
            'message': {'mid': 'test-ig-message', 'text': 'لطفاً با من تماس بگیرید 09121234567'},
        }
        body = json.dumps({'object': 'instagram', 'entry': [{'id': account, 'messaging': [message]}]}).encode()
        webhook = reverse('instagram_webhook')
        self.assertEqual(self.client.post(webhook, body, content_type='application/json').status_code, 403)
        self.assertFalse(ReferralLead.objects.exists())
        signature = 'sha256=' + hmac.new(b'app-secret-test', body, hashlib.sha256).hexdigest()
        for _ in range(2):
            response = self.client.post(webhook, body, content_type='application/json', HTTP_X_HUB_SIGNATURE_256=signature)
            self.assertEqual(response.status_code, 200)
        self.assertEqual(ReferralLead.objects.filter(status='new', notes__contains='instagram_page:greenlife_cafe').count(), 1)
        self.assertEqual(room_connections(timezone.now())['@Greenlife.cafe'], 'دایرکت دریافتی')

    def test_subscription_form_sends_token_only_to_meta(self):
        self.client.post(self.url, self.form, secure=True)
        url = reverse('instagram_message_subscription')
        response = self.client.get(url, secure=True)
        self.assertContains(response, 'action="https://graph.instagram.com/v27.0/12345678901/subscribed_apps"')
        self.assertNotContains(response, 'app-secret-test')
        self.assertIn("default-src 'none'", response['Content-Security-Policy'])
        self.assertEqual(self.client.post(url, secure=True).status_code, 405)
