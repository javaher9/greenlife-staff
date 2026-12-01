from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse


HOST = 'app.greenlifeclinics.com'
ORIGIN = 'https://' + HOST


@override_settings(LAN_MODE=False, SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True,
                   ALLOWED_HOSTS=[HOST, 'staff.greenlifeclinics.com', 'testserver'])
class TelegramSetupTests(TestCase):
    def setUp(self):
        self.url = reverse('telegram_bot_setup')
        self.client = Client(enforce_csrf_checks=True, HTTP_HOST=HOST)
        self.owner = User.objects.create_superuser('tg-owner', password='fixture')

    def test_permission_and_secure_post(self):
        self.assertEqual(self.client.get(self.url, secure=True).status_code, 302)
        self.client.force_login(User.objects.create_user(username='tg-ordinary'))
        self.assertEqual(self.client.get(self.url, secure=True).status_code, 403)
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(self.url, secure=True), 'bot-token')
        self.assertEqual(self.client.post(self.url, secure=True).status_code, 302)
        with patch('core.telegram_setup.webhook_secret', return_value='test-registration-only'):
            result = self.client.post(self.url, secure=True, HTTP_ORIGIN=ORIGIN,
                                      HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value)
        self.assertEqual(result.json(), {'secret': 'test-registration-only'})
        self.assertIn('no-store', result['Cache-Control'])

    def test_public_tls_with_http_final_hop(self):
        self.client.force_login(self.owner)
        with patch('core.telegram_setup.webhook_secret', return_value='fixture-webhook'):
            page = self.client.get(self.url, HTTP_HOST='staff.greenlifeclinics.com')
            self.assertContains(page, 'bot-token')
            self.assertNotContains(page, 'fixture-webhook')
            headers = dict(HTTP_HOST='staff.greenlifeclinics.com', HTTP_ORIGIN=ORIGIN,
                           HTTP_SEC_FETCH_SITE='same-origin',
                           HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value)
            self.assertEqual(self.client.post(self.url, **headers).json(), {'secret': 'fixture-webhook'})
            for bad in (dict(HTTP_ORIGIN=''), dict(HTTP_ORIGIN='https://example.com'),
                        dict(HTTP_SEC_FETCH_SITE='cross-site'), dict(HTTP_X_CSRFTOKEN='')):
                self.assertIn(self.client.post(self.url, **(headers | bad)).status_code, {302, 403})
            with self.settings(SESSION_COOKIE_SECURE=False):
                self.assertEqual(self.client.post(self.url, **headers).status_code, 403)
            with self.settings(LAN_MODE=True):
                self.assertEqual(self.client.post(self.url, **headers).status_code, 403)
                self.assertRedirects(self.client.get(self.url), ORIGIN + self.url, fetch_redirect_response=False)
