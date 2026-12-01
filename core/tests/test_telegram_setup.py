from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse


@override_settings(LAN_MODE=False)
class TelegramSetupTests(TestCase):
    def test_permission_transport_csrf_and_secret(self):
        url = reverse('telegram_bot_setup')
        self.assertEqual(self.client.get(url, secure=True).status_code, 302)
        ordinary = User.objects.create_user(username='tg-ordinary')
        self.client.force_login(ordinary)
        self.assertEqual(self.client.post(url, secure=True).status_code, 403)
        owner = User.objects.create_superuser('tg-owner', password='fixture')
        client = Client(enforce_csrf_checks=True)
        client.force_login(owner)
        self.assertEqual(client.get(url).status_code, 403)
        page = client.get(url, secure=True)
        self.assertContains(page, 'bot-token')
        self.assertContains(page, 'فعال‌سازی')
        self.assertNotEqual(client.post(url, secure=True).status_code, 200)
        headers = {'secure': True, 'HTTP_X_CSRFTOKEN': client.cookies['csrftoken'].value,
                   'HTTP_ORIGIN': 'https://testserver'}
        with patch('core.telegram_setup.webhook_secret', return_value='test-registration-only'):
            self.assertNotContains(page, 'test-registration-only')
            result = client.post(url, **headers)
            self.assertEqual(result.json(), {'secret': 'test-registration-only'})
            self.assertIn('no-store', result['Cache-Control'])
