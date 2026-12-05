"""Uwierzytelnienie odczytu i zapisu w panelu."""

import base64
import io
import unittest
from unittest.mock import Mock, patch

from gui import app as gui_app


def handler(headers=None, peer="127.0.0.1", path="/"):
    request = object.__new__(gui_app.Handler)
    request.headers = {"Host": "localhost:8765"} if headers is None else headers
    request.client_address = (peer, 12345)
    request.path = path
    request.close_connection = False
    return request


class AutostartTests(unittest.TestCase):
    def test_compose_autostarts_and_stops_the_child(self):
        with patch.dict("os.environ", {"GUI_AUTOSTART": "1"}), \
                patch.object(gui_app, "ThreadingHTTPServer") as server, \
                patch.object(gui_app, "BOT") as bot, \
                patch.object(gui_app.signal, "signal"):
            bot.start.return_value = (True, "started")
            server.return_value.serve_forever.side_effect = lambda: bot.start.assert_called_once()
            gui_app.main()

        server.return_value.server_close.assert_called_once()
        bot.stop.assert_called_once()


class AuthTests(unittest.TestCase):
    def check(self, token, header):
        with patch.object(gui_app, "GUI_AUTH_TOKEN", token):
            headers = {"Authorization": header} if header is not None else {}
            return handler(headers)._auth_ok()

    def test_read_without_host_or_token(self):
        self.assertTrue(self.check("", None))

    def test_correct_token_passes(self):
        self.assertTrue(self.check("s3cret", "Bearer s3cret"))

    def test_wrong_or_missing_token_fails(self):
        self.assertFalse(self.check("s3cret", "Bearer nope"))
        self.assertFalse(self.check("s3cret", None))

    def test_non_ascii_header_is_rejected_not_a_crash(self):
        self.assertFalse(self.check("s3cret", "Bearer zażółć"))

    def test_basic_accepts_only_the_panel_username_and_token(self):
        for username, allowed in (("cryptobot", True), ("alice", False)):
            credential = base64.b64encode(f"{username}:s3cret".encode()).decode()
            self.assertEqual(self.check("s3cret", f"Basic {credential}"), allowed)

    def test_rejected_browser_request_challenges_for_credentials(self):
        request = handler()
        request.requestline = "GET / HTTP/1.1"
        request.request_version = "HTTP/1.1"
        request.wfile = io.BytesIO()
        with patch.object(gui_app, "GUI_AUTH_TOKEN", "s3cret"):
            request.do_GET()
        response = request.wfile.getvalue()
        self.assertTrue(response.startswith(b"HTTP/1.1 401"))
        self.assertIn(b'WWW-Authenticate: Basic realm="Cryptobot"', response)


class HostCheckTests(unittest.TestCase):
    def ok(self, host):
        with patch.object(gui_app, "GUI_AUTH_TOKEN", ""):
            return handler({"Host": host})._auth_ok()

    def test_local_hosts_pass_without_token(self):
        for host in ("localhost:8765", "127.0.0.1:8765", "[::1]:8765"):
            self.assertTrue(self.ok(host), host)

    def test_foreign_host_is_rejected_without_token(self):
        self.assertFalse(self.ok("evil.example.com:8765"))

    def test_allowed_host_can_read_over_network_without_token(self):
        request = handler({"Host": "panel.example"}, "192.0.2.10")
        with patch.object(gui_app, "GUI_AUTH_TOKEN", ""), patch.object(gui_app, "_ALLOWED_HOSTS", {"panel.example"}):
            self.assertTrue(request._auth_ok())


class WriteAuthTests(unittest.TestCase):
    def post(self, peer, *, host="localhost:8765", token="", headers=None):
        request = handler({"Host": host, "X-GUI": "1", **(headers or {})}, peer, "/api/start")
        request._json = Mock()
        with patch.object(gui_app, "GUI_AUTH_TOKEN", token), patch.object(gui_app, "BOT") as bot:
            bot.start.return_value = (True, "started")
            request.do_POST()
        return request._json.call_args.args[1], bot.start

    def test_direct_loopback_write_keeps_working(self):
        for peer, host in (("127.0.0.1", "localhost:8765"), ("::1", "[::1]:8765")):
            with self.subTest(peer=peer):
                status, start = self.post(peer, host=host)
                self.assertEqual(status, 200)
                start.assert_called_once()

    def test_loopback_header_alone_does_not_authorize_network_writes(self):
        status, start = self.post("192.0.2.10")
        self.assertEqual(status, 403)
        start.assert_not_called()

    def test_allowlisted_host_and_proxy_headers_do_not_grant_writes(self):
        with patch.object(gui_app, "_ALLOWED_HOSTS", {"*"}):
            for peer, host, headers in (
                ("192.0.2.10", "panel.example", {"X-Forwarded-For": "127.0.0.1"}),
                ("127.0.0.1", "panel.example", {}),
                ("127.0.0.1", "localhost", {"Forwarded": "for=192.0.2.10"}),
                ("127.0.0.1", "localhost", {"X-Forwarded-Host": "panel.example"}),
            ):
                with self.subTest(peer=peer, host=host, headers=headers):
                    status, start = self.post(peer, host=host, headers=headers)
                    self.assertEqual(status, 403)
                    start.assert_not_called()

    def test_network_write_with_token_still_requires_gui_header(self):
        auth = {"Authorization": "Bearer s3cret"}
        status, start = self.post("192.0.2.10", token="s3cret", headers=auth)
        self.assertEqual(status, 200)
        start.assert_called_once()
        status, start = self.post("192.0.2.10", token="s3cret", headers={**auth, "X-GUI": ""})
        self.assertEqual(status, 403)
        start.assert_not_called()

    def test_configured_token_applies_even_on_loopback(self):
        status, start = self.post("127.0.0.1", token="s3cret")
        self.assertEqual(status, 401)
        start.assert_not_called()

    def test_generated_session_token_is_random_and_also_accepted_when_a_token_is_enforced(self):
        self.assertGreaterEqual(len(gui_app.SESSION_TOKEN), 32)
        with patch.object(gui_app, "GUI_AUTH_TOKEN", "from-env"):
            self.assertTrue(handler({"Authorization": "Bearer " + gui_app.SESSION_TOKEN})._auth_ok())
            self.assertFalse(handler({"Authorization": "Bearer nope"})._auth_ok())


class ExposureWarningTests(unittest.TestCase):
    def test_warns_when_public_without_token(self):
        self.assertIn("GUI_AUTH_TOKEN", gui_app.exposure_warning("0.0.0.0", ""))

    def test_quiet_when_local_or_protected(self):
        self.assertIsNone(gui_app.exposure_warning("127.0.0.1", ""))
        self.assertIsNone(gui_app.exposure_warning("0.0.0.0", "s3cret"))


if __name__ == "__main__":
    unittest.main()
