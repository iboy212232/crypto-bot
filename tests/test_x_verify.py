import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import x_verify


class XVerifyTests(unittest.TestCase):
    def setUp(self):
        x_verify._CACHE.clear()

    def test_extracts_twitter_handle_from_metadata(self):
        response = Mock()
        response.json.return_value = {
            "data": {"attributes": {"socials": {"twitter_handle": "https://x.com/Project_1"}}}
        }
        with patch.object(x_verify.requests, "get", return_value=response):
            self.assertEqual(x_verify.token_handle("mint"), "Project_1")

    def test_rejects_missing_bearer_token(self):
        with patch.object(x_verify, "X_BEARER_TOKEN", ""):
            ok, reason = x_verify.verify_handle("project")
        self.assertFalse(ok)
        self.assertIn("X_BEARER_TOKEN", reason)

    def test_accepts_account_meeting_configured_heuristics(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
        created = datetime(2025, 1, 1, tzinfo=timezone.utc).isoformat()
        response = Mock()
        response.json.return_value = {
            "data": {
                "created_at": created,
                "protected": False,
                "public_metrics": {
                    "followers_count": 500,
                    "tweet_count": 200,
                },
            }
        }
        with patch.object(x_verify, "X_BEARER_TOKEN", "test-token"), \
             patch.object(x_verify.requests, "get", return_value=response):
            ok, reason = x_verify.verify_handle("@project", now=now)
        self.assertTrue(ok, reason)
        self.assertIn("@project", reason)

    def test_rejects_new_or_inactive_account(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
        response = Mock()
        response.json.return_value = {
            "data": {
                "created_at": "2025-12-01T00:00:00Z",
                "protected": True,
                "public_metrics": {"followers_count": 1, "tweet_count": 0},
            }
        }
        with patch.object(x_verify, "X_BEARER_TOKEN", "test-token"), \
             patch.object(x_verify.requests, "get", return_value=response):
            ok, reason = x_verify.verify_handle("project", now=now)
        self.assertFalse(ok)
        self.assertIn("konto prywatne", reason)
        self.assertIn("wiek", reason)
        self.assertIn("obserwujący", reason)
        self.assertIn("posty", reason)

    def test_missing_social_profile_fails_closed(self):
        with patch.object(x_verify, "token_handle", return_value=None):
            ok, reason = x_verify.verify_token("mint")
        self.assertFalse(ok)
        self.assertIn("brak powiązanego profilu", reason)


if __name__ == "__main__":
    unittest.main()
