from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from core.models import EmployeeProfile, WebsiteLeadIntegrationSettings


class AnimatedRoomTests(TestCase):
    def test_management_view_and_connection_states(self):
        url = reverse('animated_agents')
        self.assertEqual(self.client.get(url).status_code, 302)
        user = User.objects.create_user('agent-room-test')
        profile, _ = EmployeeProfile.objects.update_or_create(user=user, defaults={'role':'call_center','is_active':True})
        self.client.force_login(user)
        self.assertEqual(self.client.get(url, {'format':'json'}).status_code, 403)
        profile.role = 'admin'
        profile.save()
        self.assertContains(self.client.get(url), 'ایجنتهای متحرک')
        def states():
            return {s['name']:s['on'] for g in self.client.get(url, {'format':'json'}).json()['groups'] for s in g['items']}
        self.assertFalse(states()['یوتیوب'])
        self.assertFalse(states()['ورودی مشترک وب'])
        WebsiteLeadIntegrationSettings.objects.update_or_create(pk=1, defaults={'is_enabled':True,'api_key_cipher':'test'})
        self.assertTrue(states()['ورودی مشترک وب'])
