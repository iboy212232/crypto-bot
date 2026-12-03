"""Logowanie panelu: porównanie tokenu i ostrzeżenie o otwartym panelu."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from gui import app as gui_app


def handler(header):
    return SimpleNamespace(headers={"Authorization": header} if header is not None else {})


class AuthTests(unittest.TestCase):
    def check(self, token, header):
        with patch.object(gui_app, "GUI_AUTH_TOKEN", token):
            return gui_app.Handler._auth_ok(handler(header))

    def test_no_token_means_open(self):
        self.assertTrue(self.check("", None))

    def test_correct_token_passes(self):
        self.assertTrue(self.check("s3cret", "Bearer s3cret"))

    def test_wrong_or_missing_token_fails(self):
        self.assertFalse(self.check("s3cret", "Bearer nope"))
        self.assertFalse(self.check("s3cret", None))

    def test_non_ascii_header_is_rejected_not_a_crash(self):
        self.assertFalse(self.check("s3cret", "Bearer zażółć"))


class HostCheckTests(unittest.TestCase):
    def ok(self, host):
        h = SimpleNamespace(headers={"Host": host})
        with patch.object(gui_app, "GUI_AUTH_TOKEN", ""):
            return gui_app.Handler._auth_ok(h)

    def test_local_hosts_pass_without_token(self):
        for host in ("localhost:8765", "127.0.0.1:8765", "[::1]:8765"):
            self.assertTrue(self.ok(host), host)

    def test_foreign_host_is_rejected_without_token(self):
        self.assertFalse(self.ok("evil.example.com:8765"))


class EveryoneIsAdminTests(unittest.TestCase):
    def test_admin_routes_are_open_without_a_token(self):
        with patch.object(gui_app, "GUI_AUTH_TOKEN", ""):
            self.assertTrue(gui_app.Handler._admin_ok(handler(None)))

    def test_generated_session_token_is_random_and_also_accepted_when_a_token_is_enforced(self):
        self.assertGreaterEqual(len(gui_app.SESSION_TOKEN), 32)
        with patch.object(gui_app, "GUI_AUTH_TOKEN", "from-env"):
            self.assertTrue(gui_app.Handler._auth_ok(handler("Bearer " + gui_app.SESSION_TOKEN)))
            self.assertFalse(gui_app.Handler._auth_ok(handler("Bearer nope")))


class ExposureWarningTests(unittest.TestCase):
    def test_warns_when_public_without_token(self):
        self.assertIn("GUI_AUTH_TOKEN", gui_app.exposure_warning("0.0.0.0", ""))

    def test_quiet_when_container_port_is_published_on_localhost_only(self):
        self.assertIsNone(gui_app.exposure_warning("0.0.0.0", "", bind="127.0.0.1"))
        self.assertIn("GUI_AUTH_TOKEN", gui_app.exposure_warning("0.0.0.0", "", bind="0.0.0.0"))

    def test_quiet_when_local_or_protected(self):
        self.assertIsNone(gui_app.exposure_warning("127.0.0.1", ""))
        self.assertIsNone(gui_app.exposure_warning("0.0.0.0", "s3cret"))


if __name__ == "__main__":
    unittest.main()
