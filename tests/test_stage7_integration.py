import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

import dex_bot
from dex_bot import Engine, cheap_ok, _cheap_rejection_reason, _rejection_code_for

MIN_LIQ = dex_bot.MIN_LIQ
MIN_AGE_MIN = dex_bot.MIN_AGE_MIN
MAX_AGE_H = dex_bot.MAX_AGE_H
MIN_SELLS_M5 = dex_bot.MIN_SELLS_M5
MIN_BUYERS_M5 = dex_bot.MIN_BUYERS_M5


class Stage7RuntimeIntegrationTests(unittest.TestCase):
    def test_cheap_ok_boundary_values(self):
        base = {
            "liq": MIN_LIQ, "age": MIN_AGE_MIN, "sells": MIN_SELLS_M5,
            "buyers": MIN_BUYERS_M5, "price": 1.0,
        }
        self.assertTrue(cheap_ok(base))
        self.assertFalse(cheap_ok({**base, "liq": MIN_LIQ - 1}))
        self.assertFalse(cheap_ok({**base, "age": MIN_AGE_MIN - 1}))
        self.assertFalse(cheap_ok({**base, "age": MAX_AGE_H * 60 + 1}))
        self.assertFalse(cheap_ok({**base, "sells": 1 if MIN_SELLS_M5 > 1 else 0}))
        self.assertFalse(cheap_ok({**base, "buyers": 1 if MIN_BUYERS_M5 > 1 else 0}))
        self.assertFalse(cheap_ok({**base, "price": 0}))

    def test_full_flow_cheap_filter_records_rejection(self):
        eng = Engine(persist=False)
        pool = "pool-lowliq"
        p = {
            "pool": pool, "mint": "mint-low", "name": "lowliq",
            "price": 1.0, "liq": MIN_LIQ - 1, "age": MIN_AGE_MIN,
            "pc_m5": 1, "pc_h1": 1, "buys": 10, "sells": MIN_SELLS_M5,
            "buyers": MIN_BUYERS_M5, "sellers": 2, "_source": "geckoterminal",
        }
        eng.watch[pool] = {"p": p, "safe": None}
        src = MagicMock()
        src.multi.return_value = [p]
        recorded = []
        with (
            patch("dex_bot.record_rejection", side_effect=lambda **kw: recorded.append(kw) or "rid"),
            patch("dex_bot.schedule_from_rejection"),
            patch.object(dex_bot, "memory", None),
        ):
            eng.tick(src)
        self.assertTrue(recorded)
        self.assertEqual(recorded[0]["stage"], "cheap_filter")
        self.assertEqual(recorded[0]["reason_code"], "LIQUIDITY_TOO_LOW")

    def test_transient_safety_failure_retries_without_marking_done(self):
        now = MagicMock(return_value=1000)
        eng = Engine(now=now, persist=False)
        pool = "pool-unsafe"
        p = {
            "pool": pool, "mint": "mint-unsafe", "name": "unsafe",
            "price": 1.0, "liq": MIN_LIQ + 1000, "age": MIN_AGE_MIN,
            "pc_m5": 1, "pc_h1": 1, "buys": 10, "sells": MIN_SELLS_M5,
            "buyers": MIN_BUYERS_M5, "sellers": 2, "_source": "geckoterminal",
        }
        eng.watch[pool] = {"p": p, "safe": None}
        src = MagicMock()
        src.multi.return_value = [p]
        src.safe.side_effect = [(False, "RPC: brak odpowiedzi"), (True, "ok")]
        with (
            patch("dex_bot.record_rejection") as rejected,
            patch.object(dex_bot, "memory", None),
            patch.object(dex_bot, "ai_advisor", None),
            patch.object(eng, "_entries") as entries,
        ):
            eng.tick(src)
            eng.tick(src)
            entries.assert_not_called()
            src.safe.assert_called_once_with(p["mint"])
            self.assertIn(pool, eng.watch)
            self.assertNotIn(pool, eng.done_pools())
            now.return_value += 30
            eng.tick(src)
            entries.assert_called_once_with(pool, p)
            rejected.assert_not_called()

    def test_analytics_failure_does_not_affect_trading(self):
        eng = Engine(persist=False)
        pool = "pool-unsafe2"
        p = {
            "pool": pool, "mint": "mint-unsafe2", "name": "unsafe2",
            "price": 1.0, "liq": MIN_LIQ + 1000, "age": MIN_AGE_MIN,
            "pc_m5": 1, "pc_h1": 1, "buys": 10, "sells": MIN_SELLS_M5,
            "buyers": MIN_BUYERS_M5, "sellers": 2, "_source": "geckoterminal",
        }
        eng.watch[pool] = {"p": p, "safe": None}
        src = MagicMock()
        src.multi.return_value = [p]
        src.safe.return_value = (False, "RugCheck danger: ['x']")
        with (
            patch("dex_bot.record_rejection", side_effect=RuntimeError("db down")),
            patch("dex_bot.schedule_from_rejection"),
            patch.object(dex_bot, "memory", None),
        ):
            eng.tick(src)  # must not raise
        self.assertNotIn(pool, eng.watch)

    def test_done_pools_and_state_restore(self):
        from tests.ledger_helpers import use_temp_ledger
        use_temp_ledger(self)
        eng = Engine(persist=False)
        eng.done = {"REJ|poolX", "poolY"}
        self.assertEqual(eng.done_pools(), {"poolX", "poolY"})

        # state restore via _load with temp file
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            state_path = Path(d) / "state.json"
            state_path.write_text(json.dumps({
                "pos": {}, "done": ["poolZ", "REJ|poolW"], "live_net": 0.0,
            }))
            with patch.object(dex_bot, "STATE_FILE", str(state_path)):
                eng2 = Engine(persist=True)
            self.assertIn("poolZ", eng2.done)
            self.assertIn("REJ|poolW", eng2.done)
            self.assertEqual(eng2.done_pools(), {"poolZ", "poolW"})

    def test_provider_error_vs_confirmed_risk_mapping(self):
        self.assertEqual(_rejection_code_for("GMGN: brak danych bezpieczeństwa"), "PROVIDER_UNAVAILABLE")
        self.assertEqual(_rejection_code_for("RugCheck danger: ['x']"), "RISK_FLAG")
        self.assertEqual(_rejection_code_for("mint authority aktywny"), "MINT_AUTHORITY")

    def test_rejection_code_for_cheap_reason(self):
        code, _ = _cheap_rejection_reason({"liq": 1, "age": 10, "sells": 5, "buyers": 5, "price": 1.0})
        self.assertEqual(code, "LIQUIDITY_TOO_LOW")


if __name__ == "__main__":
    unittest.main()
