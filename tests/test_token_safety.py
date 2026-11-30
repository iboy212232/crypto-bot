import unittest
from unittest.mock import patch

import dex_bot
import gmgn


class GmgnSafetyTests(unittest.TestCase):
    def test_missing_report_fails_closed(self):
        with patch.object(gmgn, "token_security", return_value=None):
            ok, reason = gmgn.safety("mint")

        self.assertFalse(ok)
        self.assertIn("brak danych", reason)

    def test_empty_report_fails_closed(self):
        with patch.object(gmgn, "token_security", return_value={}):
            ok, reason = gmgn.safety("mint")

        self.assertFalse(ok)
        self.assertIn("brak danych", reason)

    def test_undocumented_sellability_fields_do_not_reject_token(self):
        report = {"can_sell": 0, "can_not_sell": 0,
                  "honeypot": 0, "blacklist": 0,
                  "burn_status": "burn", "top_10_holder_rate": 0.2,
                  "flags": []}
        with patch.object(gmgn, "token_security", return_value=report):
            ok, reason = gmgn.safety("mint")

        self.assertTrue(ok, reason)

    def test_documented_tax_ratio_is_compared_as_percent(self):
        safe = {"buy_tax": 0.03, "sell_tax": 0.03,
                "burn_status": "burn", "top_10_holder_rate": 0.1}
        with patch.object(gmgn, "token_security", return_value=safe):
            self.assertTrue(gmgn.safety("mint")[0])

        unsafe = {**safe, "sell_tax": 0.11}
        with patch.object(gmgn, "token_security", return_value=unsafe):
            ok, reason = gmgn.safety("mint")
        self.assertFalse(ok)
        self.assertIn("sell_tax 11%", reason)

    def test_security_report_with_risk_flag_fails_closed(self):
        report = {"honeypot": 0, "blacklist": 0, "can_sell": 1,
                  "burn_ratio": 0.8, "top_10_holder_rate": 0.2,
                  "flags": ["risk"]}
        with patch.object(gmgn, "token_security", return_value=report):
            ok, reason = gmgn.safety("mint")

        self.assertFalse(ok)
        self.assertIn("flagi ryzyka", reason)

    def test_nonempty_security_report_passes_when_checks_are_clear(self):
        report = {"honeypot": 0, "blacklist": 0, "can_sell": 1,
                  "burn_ratio": 0.8, "top_10_holder_rate": 0.2,
                  "flags": []}
        with patch.object(gmgn, "token_security", return_value=report):
            ok, reason = gmgn.safety("mint")

        self.assertTrue(ok, reason)

class LiveSourceSafetyTests(unittest.TestCase):
    def test_configured_gmgn_exception_fails_closed(self):
        source = dex_bot.LiveSource()
        with patch.object(dex_bot, "gmgn") as client:
            client.available.return_value = True
            client.safety.side_effect = RuntimeError("service unavailable")
            with patch.object(source, "_rugcheck", return_value=(True, "ok", 600)):
                ok, reason, _ = source._soft_check("mint")

        self.assertFalse(ok)
        self.assertIn("GMGN", reason)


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
