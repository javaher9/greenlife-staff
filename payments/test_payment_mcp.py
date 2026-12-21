import hashlib
import json
import os
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from core.models import AuditLog, EmployeeProfile
from payments.models import PaymentEvent, PaymentRequest
from payments.payment_mcp import normalize_iban, ToolError


# Synthetic checksum-valid IBAN; no real account is used.
def test_iban():
    bban = "1234567890123456789012"
    check = 98 - int(bban + "182700") % 97
    return "IR" + str(check).zfill(2) + bban


class PaymentMCPTests(TestCase):
    token = "synthetic-payment-test-token-" + "x" * 32

    @classmethod
    def setUpTestData(cls):
        cls.actor = User.objects.create_user(username="payment-mcp-test")
        profile, _ = EmployeeProfile.objects.get_or_create(user=cls.actor)
        profile.role = "employee"
        profile.is_active = True
        profile.can_request_payments = True
        profile.can_use_sales_network = False
        profile.save()
        cls.other = User.objects.create_user(username="unrelated-payment-test")

    def setUp(self):
        self.env = patch.dict(os.environ, {
            "PAYMENT_MCP_ENABLED": "1",
            "PAYMENT_MCP_TOKEN_SHA256": hashlib.sha256(self.token.encode()).hexdigest(),
            "PAYMENT_MCP_SERVICE_USERNAME": self.actor.username,
            "PAYMENT_MCP_MAX_AMOUNT_TOMAN": "300000000",
            "PAYMENT_MCP_ALLOWED_ORIGINS": "https://client.example",
            "MCP_API_KEY": "general-test-token-" + "z" * 32,
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client = Client(enforce_csrf_checks=True)
        self.url = reverse("payments_mcp")
        self.args = {
            "amount_toman": 285000000, "description": "Synthetic invoice for test only",
            "recipient_name": "Synthetic recipient", "recipient_iban": test_iban(),
            "priority": "normal", "idempotency_key": str(uuid4()), "confirm": True,
        }

    def rpc(self, method, params=None, token=None, secure=True, **headers):
        if token is None:
            token = self.token
        return self.client.post(
            self.url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}),
            content_type="application/json", secure=secure,
            HTTP_AUTHORIZATION="Bearer " + token, **headers,
        )

    def call(self, name="create_payment_request", args=None, **kwargs):
        return self.rpc("tools/call", {"name": name, "arguments": self.args if args is None else args}, **kwargs)

    def result(self, response, error=False):
        self.assertEqual(response.status_code, 200)
        result = response.json()["result"]
        self.assertEqual(result["isError"], error)
        return json.loads(result["content"][0]["text"])

    def test_disabled_and_bad_auth_fail_closed(self):
        with patch.dict(os.environ, {"PAYMENT_MCP_ENABLED": "0"}):
            self.assertEqual(self.call().status_code, 503)
        with patch.dict(os.environ, {"PAYMENT_MCP_TOKEN_SHA256": ""}):
            self.assertEqual(self.call().status_code, 503)
        self.assertEqual(self.call(token="").status_code, 401)
        self.assertEqual(self.call(token=os.environ["MCP_API_KEY"]).status_code, 401)
        self.assertEqual(self.call(secure=False).status_code, 403)
        self.assertEqual(self.call(HTTP_ORIGIN="https://untrusted.example").status_code, 403)
        self.assertEqual(self.call(HTTP_X_STAFF_API_KEY=self.token).status_code, 401)
        self.client.force_login(self.other)
        self.assertEqual(self.call(token="").status_code, 401)
        self.assertFalse(PaymentRequest.objects.exists())

    def test_shared_general_key_is_rejected(self):
        with patch.dict(os.environ, {"MCP_API_KEY": self.token}):
            self.assertEqual(self.call().status_code, 401)

    def test_finance_key_does_not_unlock_general_mcp(self):
        response = self.client.post("/mcp/", data=json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "tools/list",
        }), content_type="application/json", secure=True, HTTP_AUTHORIZATION="Bearer " + self.token)
        self.assertEqual(response.status_code, 401)

    def test_service_account_must_remain_restricted(self):
        for field, value in [
            ("can_request_payments", False), ("can_execute_payments", True),
            ("can_manage_petty_cash", True), ("can_claim_personal_expense", True),
            ("can_use_sales_network", True), ("role", "admin"), ("is_active", False),
        ]:
            with self.subTest(field=field):
                profile = EmployeeProfile.objects.get(user=self.actor)
                original = getattr(profile, field)
                setattr(profile, field, value)
                profile.save(update_fields=[field])
                self.assertEqual(self.call().status_code, 403)
                setattr(profile, field, original)
                profile.save(update_fields=[field])
        self.actor.set_password("synthetic-password")
        self.actor.save(update_fields=["password"])
        self.assertEqual(self.call().status_code, 403)
        self.assertFalse(PaymentRequest.objects.exists())

    def test_tool_list_has_only_create_and_status(self):
        result = self.rpc("tools/list").json()["result"]
        self.assertEqual({x["name"] for x in result["tools"]}, {
            "create_payment_request", "get_payment_request_status",
        })
        for name in ["approve", "mark_paid", "transfer", "delete", "set_operational_role", "find_staff"]:
            self.assertIn("error", self.call(name=name).json())
        self.assertFalse(PaymentRequest.objects.exists())

    def test_create_pending_and_audit_then_status(self):
        result = self.result(self.call(HTTP_ORIGIN="https://client.example"))
        item = PaymentRequest.objects.get(pk=result["request_id"])
        self.assertEqual(item.state, "pending")
        self.assertEqual(item.amount_toman, 285000000)
        self.assertEqual(item.requester, self.actor)
        self.assertIsNone(item.approved_by_id)
        self.assertIsNone(item.assigned_to_id)
        self.assertIsNone(item.paid_at)
        self.assertFalse(item.payment_reference)
        self.assertFalse(item.payment_method)
        self.assertFalse(item.payment_receipt)
        self.assertEqual(list(item.events.values_list("action", flat=True)), ["created"])
        self.assertTrue(AuditLog.objects.filter(actor=self.actor, action="payment_mcp_create", object_id=str(item.pk)).exists())
        status = self.result(self.call("get_payment_request_status", {"request_id": item.pk}))
        self.assertEqual(status["state"], "pending")
        self.assertNotIn("recipient_iban", status)
        self.assertTrue(AuditLog.objects.filter(actor=self.actor, action="payment_mcp_status").exists())
        self.assertNotIn(test_iban(), str(list(AuditLog.objects.filter(actor=self.actor).values_list("metadata", flat=True))))

    def test_invalid_amount_confirmation_iban_and_extra_fields(self):
        for changes in [
            {"confirm": False}, {"confirm": 1}, {"amount_toman": 0},
            {"amount_toman": True}, {"amount_toman": 1.5}, {"amount_toman": 300000001},
            {"recipient_iban": "IR00" + "0" * 22}, {"recipient_iban": "not-iban"},
            {"state": "approved"}, {"approved_by": self.other.pk},
            {"assigned_to": self.other.pk}, {"payment_method": "bank_transfer"},
            {"idempotency_key": "not-a-uuid"}, {"description": "short"},
        ]:
            with self.subTest(changes=changes):
                self.result(self.call(args={**self.args, **changes}), error=True)
        self.assertFalse(PaymentRequest.objects.exists())

    def test_iban_normalization(self):
        value = test_iban()
        persian = value.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
        self.assertEqual(normalize_iban(" " + persian.lower() + " "), value)
        with self.assertRaises(ToolError):
            normalize_iban(value[:-1] + str((int(value[-1]) + 1) % 10))

    def test_idempotency_and_duplicate_detection(self):
        first = self.result(self.call())
        second = self.result(self.call())
        self.assertEqual(first["request_id"], second["request_id"])
        self.assertTrue(second["replayed"])
        self.result(self.call(args={**self.args, "amount_toman": 1000}), error=True)
        self.result(self.call(args={**self.args, "idempotency_key": str(uuid4())}), error=True)
        self.assertEqual(PaymentRequest.objects.count(), 1)
        self.assertEqual(PaymentEvent.objects.count(), 1)

    def test_status_is_scoped_even_for_same_requester(self):
        for requester in (self.other, self.actor):
            item = PaymentRequest.objects.create(
                kind="payment", amount_toman=1000, description="Manual unrelated request", requester=requester,
            )
            self.result(self.call("get_payment_request_status", {"request_id": item.pk}), error=True)

    def test_no_recreate_after_soft_delete(self):
        from django.utils import timezone
        first = self.result(self.call())
        PaymentRequest.objects.filter(pk=first["request_id"]).update(deleted_at=timezone.now())
        replay = self.result(self.call())
        self.assertEqual(replay["state"], "removed")
        self.assertTrue(replay["replayed"])
        self.assertEqual(PaymentRequest.all_objects.count(), 1)

    def test_no_mutation_on_notification(self):
        response = self.client.post(self.url, data=json.dumps({
            "jsonrpc": "2.0", "method": "tools/call",
            "params": {"name": "create_payment_request", "arguments": self.args},
        }), content_type="application/json", secure=True, HTTP_AUTHORIZATION="Bearer " + self.token)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(PaymentRequest.objects.exists())

    def test_audit_failure_rolls_back_request(self):
        with patch("payments.payment_mcp._audit", side_effect=RuntimeError("synthetic audit failure")):
            with self.assertRaises(RuntimeError):
                self.call()
        self.assertFalse(PaymentRequest.objects.exists())
        self.assertFalse(PaymentEvent.objects.exists())
