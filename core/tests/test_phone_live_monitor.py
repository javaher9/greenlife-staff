import json
import os
from types import SimpleNamespace
from unittest.mock import patch
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.middleware.csrf import CsrfViewMiddleware
from django.urls import reverse

from core.phone_live_monitor_views import live_pilot_exchange, live_pilot_page

class LivePilotGatewayTests(SimpleTestCase):
    def setUp(self):
        self.factory=RequestFactory()
        self.user=SimpleNamespace(pk=42,is_authenticated=True)

    def req(self,action,params,secure=True):
        request=self.factory.post(reverse("phone_live_pilot_exchange"),
            json.dumps({"action":action,"params":params}),
            content_type="application/json",secure=secure)
        request.user=self.user
        return request

    def test_default_closed(self):
        with patch.dict(os.environ,{"VOICE_LIVE_PILOT_ENABLED":"0"}):
            with self.assertRaises(Http404):live_pilot_exchange(self.req("available",{}))
            request=self.factory.get(reverse("phone_live_pilot"),secure=True)
            request.user=self.user
            with self.assertRaises(Http404):live_pilot_page(request)

    def test_runtime_lock(self):
        with patch.dict(os.environ,{"VOICE_LIVE_PILOT_ENABLED":"1","VOICE_LIVE_RUNTIME_VERIFIED":"0"}):
            with self.assertRaises(Http404):live_pilot_exchange(self.req("available",{}))

    def test_manager_and_https_required(self):
        with patch.dict(os.environ,{"VOICE_LIVE_PILOT_ENABLED":"1","VOICE_LIVE_RUNTIME_VERIFIED":"1"}):
            with patch("core.phone_live_monitor_views._owner",return_value=False):
                with self.assertRaises(PermissionDenied):live_pilot_exchange(self.req("available",{}))
            with patch("core.phone_live_monitor_views._owner",return_value=True):
                with self.assertRaises(PermissionDenied):live_pilot_exchange(self.req("available",{},False))

    @override_settings(CSRF_FAILURE_VIEW="django.views.csrf.csrf_failure")
    def test_csrf_not_exempt(self):
        request=self.req("available",{})
        middleware=CsrfViewMiddleware(lambda r:None)
        response=middleware.process_view(request,live_pilot_exchange,(),{})
        self.assertIsNotNone(response)
        self.assertEqual(response.status_code,403)

    def test_browser_cannot_grant_consent_or_spoof_manager(self):
        with patch.dict(os.environ,{"VOICE_LIVE_PILOT_ENABLED":"1","VOICE_LIVE_RUNTIME_VERIFIED":"1"}), patch("core.phone_live_monitor_views._owner",return_value=True), patch("core.phone_live_monitor_views.relay_request") as relay:
            self.assertEqual(live_pilot_exchange(self.req("consent",{"granted":True})).status_code,400)
            self.assertEqual(live_pilot_exchange(self.req("connect",{"call_id":"x","mode":"join","manager":"43"})).status_code,400)
            relay.assert_not_called()

    def test_manager_bound_to_authenticated_identity_and_audit(self):
        with patch.dict(os.environ,{"VOICE_LIVE_PILOT_ENABLED":"1","VOICE_LIVE_RUNTIME_VERIFIED":"1"}), patch("core.phone_live_monitor_views._owner",return_value=True), patch("core.phone_live_monitor_views.relay_request",return_value={"ok":True,"result":{"manager_key":"key","mode":"listen"}}) as relay, patch("core.phone_live_monitor_views.AuditLog.objects.create") as audit:
            response=live_pilot_exchange(self.req("connect",{"call_id":"abc","mode":"listen"}))
            self.assertEqual(response.status_code,200)
            self.assertEqual(json.loads(response.content)["result"]["manager_key"],"key")
            self.assertIn("no-store",response["Cache-Control"])
            relay.assert_called_once_with("connect",{"call_id":"abc","mode":"listen","manager":"42"})
            self.assertNotIn("key",audit.call_args.kwargs)

    def test_gateway_fails_closed_on_transport_error(self):
        with patch.dict(os.environ,{"VOICE_LIVE_PILOT_ENABLED":"1","VOICE_LIVE_RUNTIME_VERIFIED":"1"}), patch("core.phone_live_monitor_views._owner",return_value=True), patch("core.phone_live_monitor_views.relay_request",side_effect=OSError("private path")):
            response=live_pilot_exchange(self.req("available",{}))
            self.assertEqual(response.status_code,503)
            self.assertNotIn(b"private",response.content)

    def test_connect_without_audit_is_revoked(self):
        with patch.dict(os.environ,{"VOICE_LIVE_PILOT_ENABLED":"1","VOICE_LIVE_RUNTIME_VERIFIED":"1"}), patch("core.phone_live_monitor_views._owner",return_value=True), patch("core.phone_live_monitor_views.relay_request",side_effect=[{"ok":True,"result":{"manager_key":"key","mode":"listen"}},{"ok":True,"result":None}]) as relay, patch("core.phone_live_monitor_views.AuditLog.objects.create",side_effect=RuntimeError()):
            res=live_pilot_exchange(self.req("connect",{"call_id":"abc","mode":"listen"}))
            self.assertEqual(res.status_code,503)
            self.assertNotIn(b"key",res.content)
            relay.assert_called_with("disconnect",{"call_id":"abc","manager":"42","key":"key"})
