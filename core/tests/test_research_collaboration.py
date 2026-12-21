from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from core.models import ResearchCollaboration

@override_settings(EXECUTIVE_USERNAMES={"drjavaherian", "admin"})
class ResearchCollaborationTest(TestCase):
    def test_public_page_and_private_record(self):
        url = reverse("research_collaboration")
        self.assertEqual(self.client.get(url).status_code, 200)
        payload = {"name":"Sample", "area":"patent", "contact":"test@example.invalid"}
        self.assertEqual(self.client.post(url, payload).status_code, 200)
        self.assertFalse(ResearchCollaboration.objects.exists())
        self.assertEqual(Client(enforce_csrf_checks=True).post(url, dict(payload, consent="on")).status_code, 403)
        self.assertRedirects(self.client.post(url, dict(payload, consent="on")), reverse("research_collaboration_thanks"))
        self.assertEqual(ResearchCollaboration.objects.count(), 1)
        self.assertNotContains(self.client.get(url), "test@example.invalid")
        inbox = reverse("research_collaboration_inbox")
        self.assertEqual(self.client.get(inbox).status_code, 302)
        User = get_user_model()
        for username in ("staff", "admin"):
            self.client.force_login(User.objects.create(username=username, is_superuser=username=="admin"))
            self.assertEqual(self.client.get(inbox).status_code, 403)
        self.client.force_login(User.objects.create(username="drjavaherian"))
        self.assertContains(self.client.get(inbox), "test@example.invalid")
