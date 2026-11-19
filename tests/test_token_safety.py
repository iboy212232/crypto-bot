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

    def test_partial_report_without_sellability_fails_closed(self):
        with patch.object(gmgn, "token_security", return_value={"honeypot": 0}):
            ok, reason = gmgn.safety("mint")

        self.assertFalse(ok)
        self.assertIn("możliwości sprzedaży", reason)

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

    def test_explicit_cannot_sell_rejects_even_if_can_sell_conflicts(self):
        report = {"can_sell": 1, "can_not_sell": 1,
                  "burn_ratio": 0.8, "top_10_holder_rate": 0.2,
                  "flags": []}
        with patch.object(gmgn, "token_security", return_value=report):
            ok, reason = gmgn.safety("mint")

        self.assertFalse(ok)
        self.assertIn("can_not_sell", reason)
        self.assertIn("can_sell=1", reason)

    def test_can_sell_zero_reports_provider_value(self):
        report = {"can_sell": 0, "can_not_sell": 0,
                  "burn_ratio": 0.8, "top_10_holder_rate": 0.2,
                  "flags": []}
        with patch.object(gmgn, "token_security", return_value=report):
            ok, reason = gmgn.safety("mint")

        self.assertFalse(ok)
        self.assertIn("can_sell=0", reason)

    def test_boolean_sellability_is_supported(self):
        report = {"can_sell": True, "can_not_sell": False,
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
        engine.pos["pool|momentum_fast"] = {"sol_target": 0.01, "name": "token"}
        with patch.object(dex_bot, "record_execution"):
            result = engine._live_buy(
                "pool|momentum_fast", {"mint": "mint", "name": "token"}
            )

        self.assertFalse(result)
        self.assertFalse(engine.pos["pool|momentum_fast"].get("real"))


if __name__ == "__main__":
    unittest.main()
