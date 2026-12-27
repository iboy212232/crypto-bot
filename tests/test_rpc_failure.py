"""RPC error: the cause in the log (without keys) and one query per tick."""
import unittest
from unittest.mock import patch

import requests

import dex_bot
from rpc_manager import RpcManager


class RpcFailureTest(unittest.TestCase):
    def test_log_has_reason_without_secrets(self):
        r = requests.Response()
        r.status_code, r.url = 429, "https://rpc.example/secret-path?api-key=SECRET"
        with patch("rpc_manager.requests.post", return_value=r), \
                self.assertLogs("dexbot.rpc", "WARNING") as logs:
            self.assertIsNone(RpcManager([r.url]).post("getHealth", []))
        self.assertIn("rpc.example", logs.output[0])
        self.assertIn("HTTPError 429", logs.output[0])
        self.assertNotIn("SECRET", logs.output[0])
        self.assertNotIn("secret-path", logs.output[0])

    def test_safe_reuses_prefetch_failure_until_next_prefetch(self):
        src = dex_bot.LiveSource()
        with patch.object(dex_bot, "RPC_MANAGER") as rpc:
            rpc.post.return_value = None
            src.prefetch(["M"])
            ok, why = src.safe("M")
            self.assertEqual(rpc.post.call_count, 1)
            self.assertFalse(ok)
            self.assertIn("RPC", why)
            src.prefetch(["M"])          # the next tick asks again
            self.assertEqual(rpc.post.call_count, 2)


if __name__ == "__main__":
    unittest.main()
