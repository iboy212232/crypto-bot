import unittest
from unittest.mock import patch

import dex_bot


class LiveBuySafetyTests(unittest.TestCase):
    def test_buy_is_not_sent_if_pre_balance_cannot_be_read(self):
        class Executor:
            def token_balance(self, mint):
                raise RuntimeError("RPC unavailable")

            def buy_sol(self, mint, amount):
                raise AssertionError("swap must not be submitted")

        engine = dex_bot.Engine(persist=False, executor=Executor())
        candidate = {"sol_target": 0.01, "name": "token", "real": False}
        # Bramka L0 otwarta w teście, żeby sprawdzić dalszą ścieżkę _live_buy.
        with patch.object(dex_bot, "record_execution") as telemetry, \
             patch.object(dex_bot.live_gate, "LIVE_ENTRIES_APPROVED", True):
            status, _ = engine._live_buy(candidate, {"mint": "mint", "name": "token"})
        self.assertEqual(telemetry.call_args.args[0]["outcome"], "pre_balance_unavailable")

        self.assertEqual(status, "WAIT")
        self.assertFalse(candidate["real"])
        self.assertEqual(engine.pos, {})


if __name__ == "__main__":
    unittest.main()
