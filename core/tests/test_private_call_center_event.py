from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import Branch, EmployeeProfile
from core.private_event_models import PrivateCallCenterEvent, PrivateCallCenterGuest
from core.private_event_views import events_for


class PrivateCallCenterEventTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        U = get_user_model()
        cls.b = U.objects.create_user("test-tavana")
        cls.g = U.objects.create_user("test-gandom")
        cls.o = U.objects.create_user("test-other")
        branch = Branch.objects.create(name="Synthetic Event Branch")
        for u in (cls.b, cls.g, cls.o):
            p, _ = EmployeeProfile.objects.get_or_create(user=u)
            p.role = "call_center"
            p.branch = branch
            p.save()
        cls.event = PrivateCallCenterEvent.objects.create(slug="test-event", title="Synthetic Private Event")
        cls.event.editors.set([cls.b, cls.g])
        cls.row = PrivateCallCenterGuest.objects.create(event=cls.event, roster_key="a", position=1, name="Test Name")
        cls.other_event = PrivateCallCenterEvent.objects.create(slug="other-event", title="Other Private Event")
        cls.other_event.editors.add(cls.o)
        cls.other_row = PrivateCallCenterGuest.objects.create(event=cls.other_event, roster_key="b", position=1, name="Test Other")

    def url(self):
        return reverse("private_call_center_event", args=[self.event.slug])

    def payload(self, **kwargs):
        return {"guest": self.row.pk, "revision": 0, "name": "Corrected Test Name", "phone": "09120000000",
                "companions": 1, "note": "Synthetic note", **kwargs}

    def test_members_list_read_and_write_same_event(self):
        self.assertEqual(list(events_for(self.g)), [self.event])
        self.client.force_login(self.b)
        response = self.client.get(self.url())
        self.assertContains(response, self.row.name)
        self.assertNotContains(response, self.other_row.name)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(self.client.post(self.url(), self.payload(confirmed="on")).status_code, 302)
        self.client.force_login(self.g)
        self.assertContains(self.client.get(self.url()), "Corrected Test Name")
        self.row.refresh_from_db()
        self.assertTrue(self.row.confirmed)
        self.assertFalse(self.row.present)
        self.assertEqual(self.client.post(self.url(), self.payload(revision=1, confirmed="on", present="on")).status_code, 302)
        self.row.refresh_from_db()
        self.assertTrue(self.row.present)
        self.assertEqual(self.row.updated_by, self.g)

    def test_outside_account_and_cross_event_id_do_not_read_or_edit(self):
        self.assertEqual(list(events_for(self.o)), [self.other_event])
        self.client.force_login(self.o)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.assertEqual(self.client.post(self.url(), self.payload()).status_code, 404)
        self.client.force_login(self.b)
        self.assertEqual(self.client.post(self.url(), self.payload(guest=self.other_row.pk)).status_code, 404)
        self.row.refresh_from_db()
        self.assertEqual(self.row.revision, 0)

    def test_stale_edit_and_revocation(self):
        self.client.force_login(self.b)
        self.client.post(self.url(), self.payload(confirmed="on"))
        self.client.post(self.url(), self.payload(name="Stale"))
        self.row.refresh_from_db()
        self.assertEqual(self.row.name, "Corrected Test Name")
        self.event.editors.remove(self.b)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.assertEqual(self.client.post(self.url(), self.payload(revision=1)).status_code, 404)

    def test_unconfirmed_phone_cannot_be_saved(self):
        self.client.force_login(self.b)
        self.client.post(self.url(), self.payload(phone="09120?00000"))
        self.row.refresh_from_db()
        self.assertEqual(self.row.revision, 0)

    def test_csrf_required_for_real_session(self):
        from django.test import Client
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.b)
        # The Staff CSRF failure view redirects authenticated sessions to a fresh GET.
        response = client.post(self.url(), self.payload())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url())
        self.assertIn("no-store", response["Cache-Control"])
        self.row.refresh_from_db()
        self.assertEqual(self.row.revision, 0)
        client.get(self.url())
        token = client.cookies["csrftoken"].value
        self.assertEqual(client.post(self.url(), self.payload(confirmed="on"), HTTP_X_CSRFTOKEN=token).status_code, 302)
        self.row.refresh_from_db()
        self.assertEqual(self.row.revision, 1)
        self.assertTrue(self.row.confirmed)
