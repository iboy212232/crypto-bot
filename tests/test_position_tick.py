"""Fast price cycle for open paper positions: rate guard, 429 back-off, exits, gap log."""

import unittest
from unittest.mock import MagicMock, patch

import dex_bot
from tests.test_bot_logic import pool


def ds_pair(address="pool-1", price="0.5"):
    return dict(pairAddress=address, priceUsd=price, liquidity=dict(usd=50_000),
                baseToken=dict(address="mint-1", name="Token"))


class MinIntervalTests(unittest.TestCase):
    def test_spacing_and_block(self):
        t = [100.0]
        guard = dex_bot.MinInterval(5.0, clock=lambda: t[0])
        self.assertTrue(guard.take())
        t[0] += 4.9
        self.assertFalse(guard.take())
        t[0] += 0.1
        self.assertTrue(guard.take())
        guard.block(2.0)                    # 429: never shorter than 30 s
        t[0] += 29.0
        self.assertFalse(guard.take())
        t[0] += 1.0
        self.assertTrue(guard.take())

    def test_budgets_stay_within_40_percent_of_free_limits(self):
        src = dex_bot.LiveSource()
        self.assertGreaterEqual(src._ds_guard.sec, 60 / (300 * 0.4))
        self.assertGreaterEqual(src._gt_guard.sec, 60 / (30 * 0.4))


class QuickFetchTests(unittest.TestCase):
    def test_one_batched_request_when_dexscreener_has_all(self):
        with patch.object(dex_bot, "get_json", return_value={"pairs": [ds_pair("a"), ds_pair("b")]}) as get:
            out = dex_bot.LiveSource().quick(["a", "b"])
        self.assertEqual([p["pool"] for p in out], ["a", "b"])
        get.assert_called_once()
        self.assertEqual(get.call_args.kwargs["tries"], 1)       # no sleeping retries in the loop

    def test_429_blocks_provider_and_falls_back_to_geckoterminal(self):
        urls = []

        def fake(url, *a, **kw):
            urls.append(url)
            if "dexscreener" in url:
                kw["on_429"](1.0)
                return None
            return {"data": [{"attributes": {"address": "a", "base_token_price_usd": "2"}}]}

        src = dex_bot.LiveSource()
        with patch.object(dex_bot, "get_json", fake):
            self.assertEqual([p["price"] for p in src.quick(["a"])], [2.0])
            self.assertEqual(src.quick(["a"]), [])               # DS blocked, GT too soon
        self.assertEqual(len(urls), 2)

    def test_get_json_reports_429_without_sleeping(self):
        resp = MagicMock(status_code=429, headers={"Retry-After": "7"})
        resp.raise_for_status.side_effect = RuntimeError("429")
        waits = []
        with patch.object(dex_bot.requests, "get", return_value=resp), \
                patch.object(dex_bot.time, "sleep") as sleep:
            self.assertIsNone(dex_bot.get_json("https://x", tries=1, silent=True, on_429=waits.append))
        self.assertEqual(waits, [7.0])
        sleep.assert_not_called()


class PositionPulseTests(unittest.TestCase):
    def setUp(self):
        self.engine = dex_bot.Engine(persist=False)
        self.engine.pos["pool-1|momentum_fast"] = dict(
            pool="pool-1", arm="momentum_fast", name="Token", mint="mint-1", ref=1.0, entry=1.0,
            qty=10.0, peak=1.0, t0=self.engine.now(), liq0=50_000.0, real=False, usd=10.0)
        self.src = MagicMock()
        self.src.jup_prices.return_value = {}
        self.src.quick.return_value = [pool(price=0.5)]
        self.engine._close_position = MagicMock()

    def test_pulse_closes_stopped_position_once_per_interval(self):
        self.engine.quick_source = self.src
        self.engine.pulse()
        self.engine.pulse()
        self.src.quick.assert_called_once_with(["pool-1"])
        self.assertEqual(self.engine._close_position.call_args.args[3], "stop")

    def test_no_source_or_only_real_positions_means_no_requests(self):
        self.engine.pulse()
        self.engine.quick_source = self.src
        self.engine.pos["pool-1|momentum_fast"]["real"] = True
        self.engine.pulse()
        self.src.quick.assert_not_called()

    def test_tick_does_not_apply_older_snapshot_after_fresh_price(self):
        self.engine.quick_source = self.src
        self.src.quick.return_value = [pool(price=1.01)]
        self.src.multi.return_value = [pool(price=0.5, age=99_999.0)]
        self.engine.watch = {"pool-1": {"p": pool(), "safe": (True, "ok")}}
        ticks = iter(range(1, 1000))
        with patch.object(dex_bot.time, "monotonic", lambda: next(ticks)), \
                patch.object(dex_bot, "POSITION_TICK_SEC", 0.5):
            self.engine.tick(self.src)
        self.engine._close_position.assert_not_called()


class GapLogTests(unittest.TestCase):
    def test_exit_below_stop_logs_gap(self):
        engine = dex_bot.Engine(persist=False)
        engine._write_trade = MagicMock(return_value=False)
        pos = dict(arm="momentum_fast", name="Token", mint="m", ref=1.0, entry=1.0, qty=10.0,
                   usd=10.0, t0=engine.now(), pool="pool-1")
        engine.pos["k"] = pos
        with self.assertLogs("dexbot", "INFO") as logs:
            engine._close_position("k", pos, pool(price=0.5), "stop", 1.0)
        self.assertTrue(any("[GAP] Token (stop)" in line and "SL 0.9" in line for line in logs.output))


if __name__ == "__main__":
    unittest.main()
