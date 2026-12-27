"""Characterization tests for the core bot logic.

These tests describe behavior the bot relies on. They are intentionally
independent of the network and of the user's state files: engines are
created with isolated temporary state files, and optional integrations are
patched out.
"""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import dex_bot
from tests.ledger_helpers import use_temp_ledger


def pool(**overrides):
    base = dict(
        pool="pool-1", mint="mint-1", name="Token", price=1.0, liq=50_000.0,
        age=30.0, pc_m5=1.0, pc_h1=1.0, buys=20, sells=5,
        buyers=10, sellers=3, _source="geckoterminal",
    )
    base.update(overrides)
    return base


class EntrySignalTests(unittest.TestCase):
    def test_momentum_requires_m5_h1_and_buy_pressure(self):
        arm = dex_bot.ARMS["momentum_fast"]
        self.assertTrue(dex_bot.entry_signal(arm, pool(pc_m5=5, pc_h1=10, buys=10, sells=5)))
        self.assertFalse(dex_bot.entry_signal(arm, pool(pc_m5=4.9, pc_h1=10, buys=10, sells=5)))
        self.assertFalse(dex_bot.entry_signal(arm, pool(pc_m5=5, pc_h1=9.9, buys=10, sells=5)))
        self.assertFalse(dex_bot.entry_signal(arm, pool(pc_m5=5, pc_h1=10, buys=5, sells=5)))

    def test_dip_requires_rebound(self):
        arm = dex_bot.ARMS["dip_after_pump"]
        self.assertTrue(dex_bot.entry_signal(arm, pool(pc_m5=-8, pc_h1=30, buys=7, sells=10)))
        self.assertFalse(dex_bot.entry_signal(arm, pool(pc_m5=-21, pc_h1=30, buys=10, sells=5)))
        self.assertFalse(dex_bot.entry_signal(arm, pool(sells=0, pc_h1=0)))

    def test_flow_requires_buy_ratio_and_positive_m5(self):
        arm = dex_bot.ARMS["buy_flow"]
        self.assertTrue(dex_bot.entry_signal(arm, pool(pc_m5=1, buys=45, sells=10, buyers=25)))
        self.assertFalse(dex_bot.entry_signal(arm, pool(pc_m5=0, buys=45, sells=10, buyers=25)))
        self.assertFalse(dex_bot.entry_signal(arm, pool(pc_m5=1, buys=10, sells=10, buyers=25)))

    def test_unknown_kind_never_enters(self):
        self.assertFalse(dex_bot.entry_signal({"kind": "unknown"}, pool()))


class RiskMultiplierTests(unittest.TestCase):
    def test_multiplier_is_capped(self):
        engine = dex_bot.Engine(persist=False)
        arm = dict(dex_bot.ARMS["momentum_fast"])
        rich = pool(liq=1_000_000, pc_m5=100, pc_h1=100, buys=100, sells=1, buyers=100)
        with (
            patch.object(dex_bot, "memory", None),
            patch.object(dex_bot, "ai_advisor", None),
            patch("dex_bot.MAX_RISK_MULT", 2.0),
        ):
            self.assertLessEqual(engine._risk_mult("momentum_fast", arm, rich), 2.0)

    def test_memory_or_ai_errors_do_not_break_sizing(self):
        engine = dex_bot.Engine(persist=False)
        arm = dict(dex_bot.ARMS["momentum_fast"])
        with (
            patch.object(dex_bot, "memory") as memory,
            patch.object(dex_bot, "ai_advisor") as advisor,
            patch("dex_bot.MAX_RISK_MULT", 2.0),
        ):
            memory.pattern.side_effect = RuntimeError("db")
            advisor.confidence.side_effect = RuntimeError("ai")
            self.assertGreaterEqual(engine._risk_mult("momentum_fast", arm, pool()), 1.0)


class ExitRuleTests(unittest.TestCase):
    def _open(self, engine, arm="momentum_fast", ref=1.0, t0=None, peak=None):
        engine.pos["pool-1|" + arm] = dict(
            pool="pool-1", arm=arm, name="Token", mint="mint-1", ref=ref,
            entry=ref, qty=10.0, peak=ref if peak is None else peak,
            t0=engine.now() if t0 is None else t0, liq0=50_000.0,
            real=False, usd=10.0, risk=1.0, sol_target=0.05,
            mem=dict(liq=50_000.0, age=30.0, pc_m5=1.0, pc_h1=1.0),
        )

    def test_paper_loss_never_exceeds_stake_on_garbage_price(self):
        # a bad price tick made slippage > 100%: exit price went negative, pnl unbounded
        engine = dex_bot.Engine(persist=False)
        engine._write_trade = MagicMock()
        with patch.object(dex_bot, "memory", None), patch.object(engine, "now", return_value=10_000.0):
            self._open(engine)
            pos = engine.pos["pool-1|momentum_fast"]
            engine._close_position("pool-1|momentum_fast", pos,
                                   pool(price=1e9, liq=1_000.0), "target", 1.0)
        row = engine._write_trade.call_args.args[0]
        self.assertGreater(row["exit_price"], 0)
        self.assertGreaterEqual(row["pnl_pct"], -100.0)

    def test_stop_wins_over_time_exit(self):
        engine = dex_bot.Engine(persist=False)
        with patch.object(engine, "now", return_value=10_000.0):
            self._open(engine, t0=10_000.0 - 16 * 60)
            engine._close_position = MagicMock()
            engine._manage("pool-1|momentum_fast", pool(price=0.5, liq=50_000.0))
            self.assertEqual(engine._close_position.call_args.args[3], "stop")
            engine._manage("pool-1|momentum_fast", pool(price=1.0, liq=50_000.0))
        self.assertEqual(engine._close_position.call_args.args[3], "time")

    def test_liquidity_collapse_fires_before_stop(self):
        engine = dex_bot.Engine(persist=False)
        with patch.object(engine, "now", return_value=1.0):
            self._open(engine)
            engine._close_position = MagicMock()
            engine._manage("pool-1|momentum_fast", pool(price=0.5, liq=20_000.0))
        self.assertEqual(engine._close_position.call_args.args[3], "liq-collapse")

    def test_stop_fires_at_arm_threshold(self):
        engine = dex_bot.Engine(persist=False)
        with patch.object(engine, "now", return_value=1.0):
            self._open(engine)
            engine._close_position = MagicMock()
            engine._manage("pool-1|momentum_fast", pool(price=0.89, liq=50_000.0))
        self.assertEqual(engine._close_position.call_args.args[3], "stop")

    def test_trailing_exit_fires_before_target(self):
        engine = dex_bot.Engine(persist=False)
        with patch.object(engine, "now", return_value=1.0):
            self._open(engine, peak=1.60)
            engine._close_position = MagicMock()
            engine._manage("pool-1|momentum_fast", pool(price=1.50, liq=50_000.0))
        self.assertEqual(engine._close_position.call_args.args[3], "trailing")

    def test_target_fires_when_price_jumps_through_tp(self):
        engine = dex_bot.Engine(persist=False)
        with patch.object(engine, "now", return_value=1.0):
            self._open(engine)
            engine._close_position = MagicMock()
            engine._manage("pool-1|momentum_fast", pool(price=1.50, liq=50_000.0))
        self.assertEqual(engine._close_position.call_args.args[3], "target")

    def test_missing_price_keeps_position_open(self):
        engine = dex_bot.Engine(persist=False)
        with patch.object(engine, "now", return_value=1.0):
            self._open(engine)
            engine._close_position = MagicMock()
            engine._manage("pool-1|momentum_fast", pool(price=0, liq=0))
        engine._close_position.assert_not_called()

    def _without_price(self, alive, minutes, tick=None):
        """A position without a usable price for the given time; the engine returns."""
        engine = dex_bot.Engine(persist=False)
        engine._close_position = MagicMock()
        with patch.object(engine, "now", return_value=0.0) as clock:
            self._open(engine)
            engine._prices_alive = alive
            for minute in range(0, minutes + 1, 10):
                clock.return_value = minute * 60.0
                engine._manage("pool-1|momentum_fast", tick)
        return engine

    def test_position_without_price_is_closed_as_a_loss_after_the_limit(self):
        self._without_price(True, 50)._close_position.assert_not_called()
        for tick in (None, pool(price=1000.0)):             # no price and a rejected jump
            args = self._without_price(True, 60, tick)._close_position.call_args.args
            self.assertEqual((args[3], args[2]["liq"], args[2]["liq_reported"]), ("no-data", 0, True))
            self.assertLessEqual(args[2]["price"], 1.0)

    def test_close_without_price_books_almost_the_whole_stake_as_lost(self):
        engine = dex_bot.Engine(persist=False)
        engine._write_trade = MagicMock()
        engine._prices_alive = True
        with patch.object(dex_bot, "memory", None), patch.object(engine, "now", return_value=0.0) as clock:
            self._open(engine)
            engine._manage("pool-1|momentum_fast", None)
            clock.return_value = 3600.0
            engine._manage("pool-1|momentum_fast", None)
        self.assertEqual(engine.pos, {})
        self.assertLess(engine._write_trade.call_args.args[0]["pnl_pct"], -98)

    def test_provider_outage_never_closes_positions(self):
        self._without_price(False, 600)._close_position.assert_not_called()


class SolMarketCacheTests(unittest.TestCase):
    def test_failed_download_is_not_repeated_within_a_minute(self):
        with patch.object(dex_bot, "_SOL_MARKET", (0.0, {})), \
                patch.object(dex_bot, "get_json", return_value=None) as get, \
                patch.object(dex_bot.time, "monotonic", return_value=1000.0) as clock:
            dex_bot._fetch_sol_market_data()
            dex_bot._fetch_sol_market_data()
            self.assertEqual(get.call_count, 1)
            clock.return_value = 1061.0
            dex_bot._fetch_sol_market_data()
            self.assertEqual(get.call_count, 2)


class EntryPolicyTests(unittest.TestCase):
    @patch("dex_bot.PAPER_SINGLE_PER_MINT", False)
    def test_first_entry_pass_may_open_matching_arms_together(self):
        engine = dex_bot.Engine(persist=False)
        with (
            patch.object(engine, "_adaptive_allowed_arms", return_value=set(dex_bot.ARMS)),
            patch("dex_bot.entry_signal", side_effect=lambda c, _p: c["kind"] == "momentum"),
            patch.object(engine, "_risk_mult", return_value=1.0),
            patch.object(engine, "_record_ml_decision"),
            patch("dex_bot.memory", None),
            patch("dex_bot.LIVE_MODE", "off"),
            patch("dex_bot.TRADE_USD", 10.0),
            patch("dex_bot.MAX_POSITION_USD", 20.0),
            patch("dex_bot.MAX_ENTRY_SLIPPAGE_PCT", 10.0),
        ):
            engine._entries("pool-1", pool())
        self.assertEqual(
            {pos["arm"] for pos in engine.pos.values()},
            {"momentum_fast", "momentum_slow"},
        )

    def test_later_entry_pass_is_skipped_once_pool_has_a_position(self):
        engine = dex_bot.Engine(persist=False)
        engine.pos["pool-1|momentum_fast"] = dict(pool="pool-1", arm="momentum_fast", real=False)
        with (
            patch.object(engine, "_adaptive_allowed_arms", return_value=set(dex_bot.ARMS)),
            patch("dex_bot.entry_signal", return_value=True),
            patch.object(engine, "_risk_mult", return_value=1.0),
            patch.object(engine, "_record_ml_decision"),
            patch("dex_bot.memory", None),
            patch("dex_bot.LIVE_MODE", "off"),
        ):
            engine._entries("pool-1", pool())
        self.assertEqual(list(engine.pos), ["pool-1|momentum_fast"])


class PatternHuntTests(unittest.TestCase):
    """PATTERN buckets get extra PAPER slots over MAX_OPEN_PER_ARM and keep their place on the watch list."""

    def _memory(self, keys):
        import memory as real
        mem = MagicMock()
        mem.bucket.side_effect = real.bucket
        mem.pattern_keys.return_value = keys
        mem.check.return_value = (True, "")
        mem.pattern.return_value = bool(keys)
        return mem

    def _enter(self, keys):
        engine = dex_bot.Engine(persist=False)
        engine.pos["other|momentum_fast"] = dict(pool="other", arm="momentum_fast", real=False)
        p = pool(liq=20_000.0, age=10.0, pc_m5=5.0)
        key = dex_bot.memory.bucket("momentum_fast", 20_000.0, 10.0, 5.0) if keys else None
        with (
            patch.object(engine, "_adaptive_allowed_arms", return_value={"momentum_fast"}),
            patch("dex_bot.entry_signal", return_value=True),
            patch.object(engine, "_risk_mult", return_value=1.0),
            patch.object(engine, "_record_ml_decision"),
            patch("dex_bot.memory", self._memory({key} if key else set())),
            patch("dex_bot.ai_advisor", None),
            patch("dex_bot.LIVE_MODE", "off"),
            patch("dex_bot.MAX_OPEN_PER_ARM", 1),
            patch("dex_bot.PATTERN_EXTRA_SLOTS", 1),
            patch("dex_bot.TRADE_USD", 10.0),
            patch("dex_bot.MAX_POSITION_USD", 20.0),
            patch("dex_bot.MAX_ENTRY_SLIPPAGE_PCT", 10.0),
        ):
            engine._entries("pool-1", p)
        return engine

    def test_pattern_bucket_gets_extra_slot(self):
        self.assertIn("pool-1|momentum_fast", self._enter(keys=True).pos)

    def test_without_pattern_arm_limit_holds(self):
        self.assertNotIn("pool-1|momentum_fast", self._enter(keys=False).pos)

    def test_pattern_pool_survives_watch_limit(self):
        engine = dex_bot.Engine(persist=False)
        src = MagicMock()
        src.new_pools.return_value = [pool(pool="big", mint="m-big", liq=500_000.0, age=10.0, pc_m5=5.0),
                                      pool(pool="pat", mint="m-pat", liq=20_000.0, age=10.0, pc_m5=5.0)]
        key = dex_bot.memory.bucket("momentum_fast", 20_000.0, 10.0, 5.0)
        with (
            patch("dex_bot.memory", self._memory({key})),
            patch("dex_bot.MAX_WATCH", 1),
            patch.object(engine, "_flush_scan_events"),
        ):
            engine.scan(src)
        self.assertEqual(list(engine.watch), ["pat"])


class HaltLifecycleTests(unittest.TestCase):
    LIMITS = dict(
        MAX_LIVE_LOSS_SOL=0.15,
        MAX_DAILY_LOSS_SOL=0.10,
        MAX_LIVE_DRAWDOWN_SOL=0.10,
    )

    def _engine(self):
        engine = dex_bot.Engine(persist=False)
        engine.day = dt.date.today() - dt.timedelta(days=1)
        engine.day_loss = 0.0
        engine.halted = True
        engine.halt_reasons = set()
        engine.live_net = 0.0
        engine.live_peak = 0.0
        return engine

    def _enforce(self, engine):
        with (
            patch.multiple(dex_bot, **self.LIMITS),
            patch.object(engine, "_close_all_live") as close,
        ):
            engine._enforce_limits()
        return close

    def _load_state(self, **state):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            path = Path(directory) / "state.json"
            base = dict(
                pos={}, done=[], live_net=0.0, live_peak=0.0,
                day_loss=0.0, halted=False,
                day=dt.date.today().isoformat(),
            )
            base.update(state)
            path.write_text(json.dumps(base), encoding="utf-8")
            with (
                patch.multiple(dex_bot, **self.LIMITS),
                patch.object(dex_bot, "STATE_FILE", str(path)),
            ):
                use_temp_ledger(self)
                return dex_bot.Engine(persist=True)

    def test_daily_halt_clears_on_new_day(self):
        engine = self._engine()
        engine.halt_reasons = {"daily"}
        engine.day_loss = 0.10
        close = self._enforce(engine)
        self.assertFalse(engine.halted)
        self.assertNotIn("daily", engine.halt_reasons)
        close.assert_not_called()

    def test_net_loss_halt_survives_new_day(self):
        engine = self._engine()
        engine.halt_reasons = {"net"}
        engine.live_net = -0.15
        close = self._enforce(engine)
        self.assertTrue(engine.halted)
        self.assertIn("net", engine.halt_reasons)
        close.assert_called_once()

    def test_recovered_net_loss_halt_survives_new_day(self):
        engine = self._engine()
        engine.halt_reasons = {"net"}
        engine.live_net = -0.05
        close = self._enforce(engine)
        self.assertTrue(engine.halted)
        self.assertIn("net", engine.halt_reasons)
        close.assert_not_called()

    def test_drawdown_halt_survives_new_day(self):
        engine = self._engine()
        engine.halt_reasons = {"drawdown"}
        engine.live_net = -0.10
        engine.live_peak = 0.0
        close = self._enforce(engine)
        self.assertTrue(engine.halted)
        self.assertIn("drawdown", engine.halt_reasons)
        close.assert_called_once()

    def test_recovered_drawdown_halt_survives_new_day(self):
        engine = self._engine()
        engine.halt_reasons = {"drawdown"}
        engine.live_net = -0.05
        engine.live_peak = 0.0
        close = self._enforce(engine)
        self.assertTrue(engine.halted)
        self.assertIn("drawdown", engine.halt_reasons)
        close.assert_not_called()

    def test_legacy_halt_without_reason_stays_latched_on_new_day(self):
        engine = self._engine()
        close = self._enforce(engine)
        self.assertTrue(engine.halted)
        self.assertIn("unknown", engine.halt_reasons)
        close.assert_not_called()

    def test_load_clears_daily_halt_after_day_change(self):
        engine = self._load_state(
            day_loss=0.10, halted=True, halt_reasons=["daily"],
            day=(dt.date.today() - dt.timedelta(days=1)).isoformat(),
        )
        self.assertFalse(engine.halted)
        self.assertEqual(engine.day, dt.date.today())
        self.assertNotIn("daily", engine.halt_reasons)

    def test_load_keeps_halt_when_net_loss_still_exceeded(self):
        engine = self._load_state(
            live_net=-0.15, halted=True, halt_reasons=["net"],
            day=(dt.date.today() - dt.timedelta(days=1)).isoformat(),
        )
        self.assertTrue(engine.halted)
        self.assertIn("net", engine.halt_reasons)
        self.assertEqual(engine.day_loss, 0.0)

    def test_load_keeps_recovered_net_loss_halt(self):
        engine = self._load_state(
            live_net=-0.05, halted=True, halt_reasons=["net"],
            day=(dt.date.today() - dt.timedelta(days=1)).isoformat(),
        )
        self.assertTrue(engine.halted)
        self.assertIn("net", engine.halt_reasons)

    def test_load_legacy_halt_without_reasons_stays_latched(self):
        engine = self._load_state(
            halted=True,
            day=(dt.date.today() - dt.timedelta(days=1)).isoformat(),
        )
        self.assertTrue(engine.halted)
        self.assertIn("unknown", engine.halt_reasons)

    def test_save_load_roundtrip_preserves_halt_reasons(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            root = Path(directory)
            with (
                patch.multiple(dex_bot, **self.LIMITS),
                patch.object(dex_bot, "STATE_FILE", str(root / "state.json")),
            ):
                use_temp_ledger(self)
                engine = dex_bot.Engine(persist=True)
                engine.halted = True
                engine.halt_reasons = {"net"}
                engine.live_net = -0.05
                engine.live_peak = 0.0
                engine.day_loss = 0.0
                engine.day = dt.date.today()
                engine._save()
                loaded = dex_bot.Engine(persist=True)
        self.assertTrue(loaded.halted)
        self.assertEqual(loaded.halt_reasons, {"net"})

    def _enforce_today(self, engine):
        engine.day = dt.date.today()
        engine.halted = False
        with (
            patch.multiple(dex_bot, **self.LIMITS),
            patch.object(engine, "_close_all_live"),
            patch.object(engine, "_stage_demote"),
            patch.object(dex_bot, "_notify") as notify,
        ):
            engine._enforce_limits()
        return notify

    def test_new_daily_and_drawdown_halts_send_kill_switch_alerts(self):
        engine = self._engine()
        engine.day_loss = 0.10
        engine.live_peak = 0.05
        engine.live_net = -0.05
        notify = self._enforce_today(engine)
        events = [c.args[0] for c in notify.call_args_list]
        keys = [c.args[1] for c in notify.call_args_list]
        self.assertEqual(events, ["kill_switch", "kill_switch"])
        self.assertEqual(len(set(keys)), 2)
        self.assertTrue(keys[0].endswith(":daily"))
        self.assertTrue(keys[1].endswith(":drawdown"))

    def test_net_halt_alert_shares_key_with_sell_path(self):
        engine = self._engine()
        engine.live_net = -0.15
        engine.live_peak = -0.15
        notify = self._enforce_today(engine)
        notify.assert_called_once()
        self.assertEqual(notify.call_args.args[1], f"{engine.now() // 86400:.0f}")

    def test_already_latched_halt_does_not_alert_again(self):
        engine = self._engine()
        engine.halt_reasons = {"daily"}
        engine.day_loss = 0.10
        notify = self._enforce_today(engine)
        notify.assert_not_called()


class HaltedLiveTickTests(unittest.TestCase):
    def test_halted_bot_still_manages_real_positions(self):
        engine = dex_bot.Engine(persist=False, executor=object())
        engine.halted = True
        engine.pos["pool-1|momentum_fast"] = {"pool": "pool-1", "real": True}
        with (
            patch.object(engine, "_enforce_limits"),
            patch.object(engine, "_manage_live") as manage,
            patch.object(engine, "_save"),
            patch("dex_bot.LIVE_MODE", "live"),
            patch("dex_bot.memory", None),
        ):
            engine.live_tick()
        manage.assert_called_once()

    def test_live_tick_still_respects_mode_and_executor(self):
        engine = dex_bot.Engine(persist=False, executor=object())
        engine.pos["pool-1|momentum_fast"] = {"pool": "pool-1", "real": True}
        with (
            patch.object(engine, "_enforce_limits") as enforce,
            patch.object(engine, "_manage_live") as manage,
            patch("dex_bot.LIVE_MODE", "quote"),
        ):
            engine.live_tick()
        enforce.assert_not_called()
        manage.assert_not_called()


class LiveRiskGateTests(unittest.TestCase):
    LIMITS = HaltLifecycleTests.LIMITS

    def test_gate_blocks_each_hard_limit(self):
        engine = dex_bot.Engine(persist=False)
        engine.halted = False
        engine.live_net = 0.0
        engine.day_loss = 0.0
        engine.live_peak = 0.0
        with patch.multiple(dex_bot, **self.LIMITS):
            self.assertTrue(engine._live_risk_ok())
            engine.halted = True
            self.assertFalse(engine._live_risk_ok())
            engine.halted = False
            engine.live_net = -0.15
            self.assertFalse(engine._live_risk_ok())
            engine.live_net = 0.0
            engine.day_loss = 0.10
            self.assertFalse(engine._live_risk_ok())
            engine.day_loss = 0.0
            engine.live_peak = 0.10
            self.assertFalse(engine._live_risk_ok())

    def test_gate_allows_trading_inside_all_limits(self):
        engine = dex_bot.Engine(persist=False)
        engine.halted = False
        engine.live_net = 0.15
        engine.day_loss = 0.05
        engine.live_peak = 0.20
        with patch.multiple(dex_bot, **self.LIMITS):
            self.assertTrue(engine._live_risk_ok())

    def test_entries_block_real_buy_when_a_hard_limit_is_breached(self):
        cases = (
            dict(day_loss=0.10),
            dict(live_net=-0.15),
            dict(live_net=0.0, live_peak=0.10),
        )
        for case in cases:
            with self.subTest(case=case):
                executor = MagicMock()
                executor.check_entry.return_value = {"ok": True}
                engine = dex_bot.Engine(persist=False, executor=executor)
                for name, value in case.items():
                    setattr(engine, name, value)
                engine.live_peak = max(engine.live_peak, engine.live_net, 0.0)
                with (
                    patch.multiple(dex_bot, **self.LIMITS),
                    patch("dex_bot.entry_signal", side_effect=lambda c, _p: c["kind"] == "momentum"),
                    patch.object(engine, "_risk_mult", return_value=1.0),
                    patch.object(engine, "_adaptive_allowed_arms", return_value=set(dex_bot.ARMS)),
                    patch.object(engine, "_is_live_arm", return_value=True),
                    patch.object(engine, "_sol_ok", return_value=True),
                    patch.object(engine, "_live_buy") as live_buy,
                    patch.object(engine, "_live_audit") as audit,
                    patch.object(dex_bot.live_gate, "LIVE_ENTRIES_APPROVED", True),
                    patch("dex_bot.ai_advisor", None),
                    patch.object(engine, "_record_ml_decision"),
                    patch("dex_bot.TRADE_USD", 10.0),
                    patch("dex_bot.MAX_POSITION_USD", 20.0),
                    patch("dex_bot.TRADE_SOL", 0.05),
                    patch("dex_bot.LIVE_MAX_OPEN", 2),
                    patch("dex_bot.MAX_ENTRY_SLIPPAGE_PCT", 10.0),
                    patch("dex_bot.memory", None),
                    patch("dex_bot.LIVE_MODE", "live"),
                ):
                    engine._entries("pool-1", pool())
                live_buy.assert_not_called()
                # A blocked LIVE entry does not create a PAPER position.
                self.assertEqual(engine.pos, {})
                self.assertEqual({c.args[0] for c in audit.call_args_list}, {"BLOCKED"})
                self.assertEqual({c.args[3] for c in audit.call_args_list},
                                 {"risk_limit_or_halt"})


class ChampionTests(unittest.TestCase):
    def test_champion_requires_min_samples_and_positive_median(self):
        engine = dex_bot.Engine(persist=False)
        engine.trades = [
            dict(arm="momentum_fast", pnl_pct=5.0) for _ in range(dex_bot.MIN_N)
        ]
        self.assertEqual(engine.champion(), "momentum_fast")
        engine.trades = engine.trades[:-1]
        self.assertIsNone(engine.champion())

    def test_champion_ignores_non_positive_median(self):
        engine = dex_bot.Engine(persist=False)
        engine.trades = [
            dict(arm="momentum_fast", pnl_pct=1000.0),
        ] + [
            dict(arm="momentum_fast", pnl_pct=-10.0)
            for _ in range(dex_bot.MIN_N - 1)
        ]
        self.assertIsNone(engine.champion())


class ReportChampionConsistencyTests(unittest.TestCase):
    def test_report_uses_same_champion_as_champion_method(self):
        engine = dex_bot.Engine(persist=False)
        engine.trades = [
            dict(arm="momentum_fast", pnl_pct=2.0) for _ in range(dex_bot.MIN_N)
        ]
        with (
            patch("dex_bot.log.info") as info,
            patch("dex_bot.memory", None),
            patch("dex_bot.ai_advisor", None),
        ):
            engine.report()
        self.assertEqual(engine.champion(), "momentum_fast")
        self.assertIn("champion: momentum_fast", info.call_args.args[0])




class JupiterPriceTests(unittest.TestCase):
    def test_position_pulse_prefers_jupiter_price_and_keeps_ds_liquidity(self):
        engine = dex_bot.Engine(persist=False)
        engine.pos["pool-1|momentum_fast"] = dict(pool="pool-1", mint="mint-1", arm="momentum_fast", real=False)
        src = MagicMock()
        src.quick.return_value = [pool(price=1.0, liq=50_000.0)]
        src.jup_prices.return_value = {"mint-1": 0.8}
        engine.quick_source = src
        engine._manage = MagicMock()
        engine.position_pulse()
        src.jup_prices.assert_called_once_with({"mint-1"})
        p = engine._manage.call_args.args[1]
        self.assertEqual((p["price"], p["liq"]), (0.8, 50_000.0))

    def test_jupiter_alone_still_manages_position(self):
        engine = dex_bot.Engine(persist=False)
        engine.pos["pool-1|momentum_fast"] = dict(pool="pool-1", mint="mint-1", arm="momentum_fast", real=False)
        src = MagicMock()
        src.quick.return_value = []
        src.jup_prices.return_value = {"mint-1": 0.8}
        engine.quick_source = src
        engine._manage = MagicMock()
        engine.position_pulse()
        self.assertEqual(engine._manage.call_args.args[1], {"pool": "pool-1", "liq": 0, "price": 0.8})

    def test_jup_prices_parses_and_skips_bad_values(self):
        src = dex_bot.LiveSource()
        reply = {"mint-1": {"usdPrice": 0.8}, "mint-2": {"usdPrice": 0}, "mint-3": None}
        with patch("dex_bot.get_json", return_value=reply) as gj:
            self.assertEqual(src.jup_prices({"mint-1", "mint-2", "mint-3"}), {"mint-1": 0.8})
            self.assertEqual(src.jup_prices({"mint-1"}), {})  # rate guard: one call per JUP_PRICE_SEC
        self.assertEqual(gj.call_count, 1)


if __name__ == "__main__":
    unittest.main()
