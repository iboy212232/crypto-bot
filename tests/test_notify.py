"""ntfy: kolejka, ponowienia, deduplikacja, cisza nocna, brak wycieku tokenu."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

import settings_admin as sa
from settings_admin import notify

NOON = time.mktime((2030, 1, 1, 12, 0, 0, 0, 1, -1))
NIGHT = time.mktime((2030, 1, 1, 23, 30, 0, 0, 1, -1))


def resp(code):
    r = MagicMock()
    r.status_code = code
    return r


class NotifyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "s.sqlite3"
        sa.update({"NTFY_ENABLED": "on", "NTFY_TOPIC": "bot",
                   "NTFY_QUIET": "22:00-07:00"}, "owner", self.path)
        env = patch.dict("os.environ", {"NTFY_TOKEN": "tk_secret",
                                        "NTFY_URL": "https://ntfy.example"})
        env.start()
        self.addCleanup(env.stop)

    def emit(self, event="needs_review", key="k1"):
        return notify.emit(event, key, "T", "B", self.path)

    def status(self):
        return [(h["status"], h["attempts"]) for h in notify.history(path=self.path)]

    def test_disabled_does_nothing_and_creates_no_rows(self):
        sa.update({"NTFY_ENABLED": "off"}, "owner", self.path)
        self.assertFalse(self.emit())
        self.assertEqual(notify.history(path=self.path), [])

    def test_muted_event_is_not_queued_but_test_always_is(self):
        sa.update({"NTFY_MUTE": "position_closed,test"}, "owner", self.path)
        self.assertFalse(self.emit("position_closed"))
        self.assertTrue(self.emit("needs_review"))
        self.assertTrue(notify.emit("test", "t1", "T", "B", self.path))
        sa.update({"NTFY_MUTE": ""}, "owner", self.path)             # odciszenie z panelu
        self.assertTrue(self.emit("position_closed", "k2"))

    def test_status_hides_token_and_userinfo(self):
        with patch.dict("os.environ", {"NTFY_URL": "https://user:pw@ntfy.example"}):
            st = notify.status(self.path)
        self.assertEqual((st["url"], st["token_set"], st["topic"]), ("https://ntfy.example", True, "bot"))
        self.assertNotIn("tk_secret", repr(st))
        self.assertIn("needs_review", [e["name"] for e in st["events"]])

    def test_success_sends_json_with_bearer_and_marks_sent(self):
        self.emit()
        with patch.object(notify.requests, "post", return_value=resp(200)) as post:
            self.assertEqual(notify.deliver_due(self.path, NOON), 1)
        kw = post.call_args.kwargs
        self.assertEqual(kw["headers"], {"Authorization": "Bearer tk_secret"})
        self.assertEqual(kw["json"]["topic"], "bot")
        self.assertTrue(post.call_args.args[0].startswith("https://"))
        self.assertFalse(kw["allow_redirects"])
        self.assertNotIn("verify", kw)             # TLS zostaje domyślnie weryfikowany
        self.assertEqual(self.status(), [("sent", 1)])

    def test_token_is_not_sent_over_http_or_with_userinfo(self):
        for url in ("http://ntfy.lan", "https://user:pw@ntfy.example"):
            with patch.dict("os.environ", {"NTFY_URL": url}):
                self.emit(key=url)
                with patch.object(notify.requests, "post", return_value=resp(200)) as post:
                    notify.deliver_due(self.path, NOON)
                self.assertEqual(post.call_args.kwargs["headers"], {})

    def test_duplicate_key_is_queued_once(self):
        self.assertTrue(self.emit())
        self.assertFalse(self.emit())
        self.assertEqual(len(notify.history(path=self.path)), 1)

    def test_auth_failure_is_final_no_retry(self):
        self.emit()
        with patch.object(notify.requests, "post", return_value=resp(401)):
            notify.deliver_due(self.path, NOON)
        self.assertEqual(self.status(), [("failed", 1)])

    def test_timeout_retries_with_backoff_then_fails_and_redacts_token(self):
        self.emit()
        err = requests.Timeout("boom tk_secret")
        t = NOON
        with patch.object(notify.requests, "post", side_effect=err):
            for _ in range(notify.MAX_ATTEMPTS + 2):
                notify.deliver_due(self.path, t)
                t += 100_000
        self.assertEqual(self.status(), [("failed", notify.MAX_ATTEMPTS)])
        self.assertNotIn("tk_secret", str(notify.history(path=self.path)))

    def test_not_retried_before_backoff_elapsed(self):
        self.emit()
        with patch.object(notify.requests, "post", side_effect=requests.ConnectionError("x")) as post:
            notify.deliver_due(self.path, NOON)
            notify.deliver_due(self.path, NOON + 1)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(self.status(), [("retrying", 1)])

    def test_quiet_hours_hold_normal_but_not_critical(self):
        self.emit("position_closed", "p1")
        self.emit("needs_review", "r1")
        with patch.object(notify.requests, "post", return_value=resp(200)):
            self.assertEqual(notify.deliver_due(self.path, NIGHT), 1)
            by = {h["event"]: h["status"] for h in notify.history(path=self.path)}
            self.assertEqual(by, {"position_closed": "queued", "needs_review": "sent"})
            self.assertEqual(notify.deliver_due(self.path, NOON), 1)

    def test_queue_survives_restart(self):
        self.emit()
        self.assertEqual(self.status(), [("queued", 0)])      # nowe połączenie czyta ten sam wiersz

    def test_quiet_window_across_midnight(self):
        self.assertTrue(notify.in_quiet("22:00-07:00", NIGHT))
        self.assertFalse(notify.in_quiet("22:00-07:00", NOON))
        self.assertFalse(notify.in_quiet("", NIGHT))

    def test_settings_reject_bad_url_and_topic(self):
        for k, v in (("NTFY_URL", "https://evil.example"), ("NTFY_TOPIC", "a b"),
                     ("NTFY_QUIET", "25:00-01:00")):
            with self.assertRaises(sa.SettingsError):
                sa.update({k: v}, "owner", self.path)

    def test_test_notification_goes_out(self):
        with patch.object(notify.requests, "post", return_value=resp(200)):
            row = notify.send_test(self.path)[0]
        self.assertEqual((row["event"], row["status"]), ("test", "sent"))


if __name__ == "__main__":
    unittest.main()
