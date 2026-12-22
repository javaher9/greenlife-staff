from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .phone_lock.models import InventoryLock


@override_settings(TELEPHONE_PIN_ENABLED=True, EXECUTIVE_USERNAMES={'drjavaherian', 'admin', 'other_exec'})
class PinTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user('drjavaherian', password='test-owner')
        self.admin = get_user_model().objects.create_user('admin')
        self.url = reverse('telephone_pin')
        self.listing = reverse('telephone_inventory')
        self.data = dict(mode='setup', password='۰۱۲۳', password_confirm='۰۱۲۳', new_password='test-owner')

    def enroll(self):
        self.client.force_login(self.owner)
        self.assertRedirects(self.client.post(self.url, self.data), self.listing)
        self.assertFalse(InventoryLock.objects.get().digest in ('0123', '۰۱۲۳'))

    def test_enrollment(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.post(self.url, self.data), 'مالک')
        self.assertFalse(InventoryLock.objects.filter(digest__gt='').exists())
        self.client.force_login(self.owner)
        self.assertContains(self.client.post(self.url, dict(self.data, new_password='wrong')), 'صحیح نیست')
        self.assertContains(self.client.post(self.url, dict(self.data, password='123')), 'چهار رقم')
        self.enroll()

    def test_relock(self):
        self.enroll()
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.get(self.listing), self.url)
        self.assertRedirects(self.client.post(reverse('telephone_line_new'), {}), self.url)
        self.assertRedirects(self.client.post(self.url, dict(mode='unlock', password='0123')), self.listing)
        self.client.get(reverse('phone_center'))
        self.assertRedirects(self.client.get(self.listing), self.url)

    def test_block(self):
        self.enroll()
        for i in range(5):
            response = self.client.post(self.url, dict(mode='unlock', password='8765'))
        self.assertContains(response, '۱۵ دقیقه')
        client = Client()
        client.force_login(self.admin)
        self.assertContains(client.post(self.url, dict(mode='unlock', password='0123')), '۱۵ دقیقه')
        self.assertRedirects(client.get(self.listing), self.url)

    def test_denied(self):
        self.client.force_login(get_user_model().objects.create_user('other_exec', is_superuser=True))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.owner)
        self.assertEqual(csrf.post(self.url, self.data).status_code, 403)
