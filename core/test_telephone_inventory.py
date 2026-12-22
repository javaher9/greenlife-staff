from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import TelephoneBill, TelephoneLine, TelephoneLineChange


@override_settings(EXECUTIVE_USERNAMES={"drjavaherian", "other_exec"})
class TelephoneInventoryTests(TestCase):
    def setUp(self):
        user = get_user_model()
        self.owner = user.objects.create_user("drjavaherian")
        self.other = user.objects.create_user("other_exec", is_staff=True, is_superuser=True)
        self.line = TelephoneLine.objects.create(number="09000000001", kind="sim", owner="green")
        self.url = reverse("telephone_inventory")

    @override_settings(EXECUTIVE_USERNAMES={"admin", "drjavaherian"})
    def test_admin_direct_access_without_pin(self):
        from .phone_lock.models import InventoryLock
        self.client.force_login(get_user_model().objects.create_user("admin"))
        self.assertContains(self.client.get(self.url), self.line.number)
        self.assertRedirects(self.client.get(reverse("telephone_pin")), self.url)
        self.assertRedirects(self.client.post(reverse("telephone_pin"), {"mode": "setup"}), self.url)
        self.assertFalse(InventoryLock.objects.exists())

    def test_private_reads_and_writes(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.other)
        for name, args in (("telephone_inventory", []), ("telephone_line_new", []),
                           ("telephone_line_edit", [self.line.pk]), ("telephone_bill_new", []),
                           ("telephone_bill_edit", [999])):
            url = reverse(name, args=args)
            self.assertEqual(self.client.get(url).status_code, 403)
            if name != "telephone_inventory":
                self.assertEqual(self.client.post(url, {}).status_code, 403)
        self.assertEqual(TelephoneLine.objects.count(), 1)

    def test_phone_center_inventory_link_checks_access(self):
        menu = reverse("phone_center")
        gate = self.url
        self.client.force_login(self.owner)
        page = self.client.get(menu)
        self.assertContains(page, f'href="{gate}">لیست همه تلفن‌ها')
        self.assertNotContains(self.client.get(reverse("executive_workspace")), f'href="{self.url}"')
        self.assertContains(self.client.get(gate), f'href="{menu}">مرکز تلفن گرین‌لایف')
        self.client.force_login(self.other)
        other_menu = self.client.get(menu)
        self.assertContains(page, f'data-inventory-url="{gate}"')
        self.assertNotContains(other_menu, "data-inventory-url")
        self.assertContains(other_menu, "ویژه مالک")
        self.assertEqual(other_menu.status_code, 200)
        self.assertNotContains(other_menu, f'href="{gate}"')
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_group_filter_and_cache(self):
        self.client.force_login(self.owner)
        response = self.client.get(self.url)
        self.assertContains(response, "تخصیص‌نیافته")
        self.assertContains(response, self.line.number)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertNotContains(self.client.get(self.url, {"center": "pounak"}), self.line.number)
        self.assertContains(self.client.get(self.url, {"group": "owner"}), "زندگی سبز امروز")
        self.assertContains(self.client.get(reverse("telephone_line_edit", args=[self.line.pk])), "وضعیت خط")

    def test_add_and_handover_history(self):
        self.client.force_login(self.owner)
        values = dict(number="0900 000 0002", carrier="shatel", kind="sim", owner="well", center="call",
                      usage="unused", state="active", staff_connection="off",
                      assistant_connection="off", custodian="Test custodian",
                      custodian_center="pounak", handover_receipt="demo", inbound_test="unknown", outbound_test="unknown")
        self.assertRedirects(self.client.post(reverse("telephone_line_new"), values), self.url)
        line = TelephoneLine.objects.get(number="09000000002")
        self.assertEqual(line.carrier, "shatel")
        self.assertContains(self.client.get(self.url, {"carrier": "shatel"}), "شاتل")
        self.assertNotContains(self.client.get(self.url, {"carrier": "mci"}), line.number)
        self.assertEqual(TelephoneLineChange.objects.get(line=line).current["custodian"], "Test custodian")
        values.update(custodian="", sim_returned="on")
        self.assertRedirects(self.client.post(reverse("telephone_line_edit", args=[line.pk]), values), self.url)
        self.assertTrue(line.changes.latest("pk").current["sim_returned"])
        self.assertFalse(line.changes.latest("pk").current["accounts_returned"])

    def test_one_shared_bill_and_no_payment_action(self):
        self.client.force_login(self.owner)
        other = TelephoneLine.objects.create(number="09000000003", kind="sip", owner="well")
        values = {"lines": [self.line.pk, other.pk], "reference": "test-only", "amount": 100, "payer": "well"}
        self.assertRedirects(self.client.post(reverse("telephone_bill_new"), values), self.url)
        self.assertEqual(TelephoneBill.objects.count(), 1)
        self.assertEqual(TelephoneBill.objects.get().lines.count(), 2)
        self.assertContains(self.client.post(reverse("telephone_bill_new"), values), "test-only")
        self.assertEqual(TelephoneBill.objects.count(), 1)

    def test_csrf_required(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        url = reverse("telephone_line_new")
        values = dict(number="09000000004", kind="sim", owner="well", center="call",
                      usage="unused", state="active", staff_connection="off",
                      assistant_connection="off", inbound_test="unknown", outbound_test="unknown")
        response = client.post(url, values)
        self.assertIn(response.status_code, (302, 403))
        self.assertEqual(response.headers.get("Cache-Control", ""), "no-store" if response.status_code == 302 else response.headers.get("Cache-Control", ""))
        self.assertFalse(TelephoneLine.objects.filter(number=values["number"]).exists())
