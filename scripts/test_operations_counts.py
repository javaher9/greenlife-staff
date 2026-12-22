"""Run python3 -m unittest discover -s scripts -p test_operations_counts.py"""
import unittest
from operations_counts import report, get, NoRedirect

ENV = dict(CHATWOOT_URL="https://chat.example", CHATWOOT_TOKEN="dummy",
           CHATWOOT_ACCOUNT_ID="2", OPENPROJECT_URL="https://projects.example",
           OPENPROJECT_TOKEN="dummy")


class CountsTests(unittest.TestCase):
    def test_counts(self):
        def fetch(origin, path, headers):
            if "chat" in origin:
                self.assertIn("/2/conversations/meta?status=open", path)
                self.assertEqual(headers["api_access_token"], "dummy")
                return {"meta": {"all_count": 6, "unassigned_count": 2}}
            self.assertIn("status_id", path)
            self.assertTrue(headers["Authorization"].startswith("Basic "))
            return {"total": 0}
        result = report(ENV, fetch)
        self.assertEqual(result["chatwoot"]["unassigned"], 2)
        self.assertEqual(result["openproject"]["open"], 0)

    def test_missing(self):
        self.assertEqual(report({})["chatwoot"], {"status": "unconfigured"})

    def test_bad_response(self):
        result = report(ENV, lambda *args: {"total": True, "meta": {}})
        self.assertTrue(all(v == {"status": "error"} for v in result.values()))

    def test_isolated_failure(self):
        def fetch(origin, *args):
            if "chat" in origin:
                raise OSError("dummy")
            return {"total": 4}
        result = report(ENV, fetch)
        self.assertNotIn("dummy", str(result))
        self.assertEqual(result["openproject"]["open"], 4)

    def test_transport(self):
        for origin in ("http://example.org", "https://user@example.org"):
            with self.assertRaises(ValueError):
                get(origin, "/", {})
        self.assertIsNone(NoRedirect().redirect_request(None))
