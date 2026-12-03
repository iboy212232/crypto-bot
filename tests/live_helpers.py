"""Wspólne atrapy testów LIVE. Bez sieci, bez portfela, pliki tylko tymczasowe."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import dex_bot

KEY = "pool|momentum_fast"
POOL = {"mint": "mint", "name": "token", "price": 1.0, "liq": 100000.0, "age": 10,
        "pc_m5": 1, "pc_h1": 1, "buys": 10, "sells": 5, "buyers": 5, "sellers": 2}
BUY_OK = {"out_amount": 1000, "in_amount": 10_000_000, "sig": "sig-buy", "router": "iris"}
SELL_OK = {"out_amount": 9_000_000, "in_amount": 1000, "sig": "sig-sell", "router": "iris"}


def fake_executor(sol=1.0, tokens=1000):
    executor = MagicMock()
    executor.pub = "pub"
    executor.check_entry.return_value = {"ok": True}
    executor.sol_balance.return_value = int(sol * 1e9)
    executor.token_balance.return_value = tokens
    executor.quote.return_value = {"out_amount": 1_000_000}   # głęboko pod stopem
    executor.buy_sol.return_value = dict(BUY_OK)
    executor.sell_all.return_value = dict(SELL_OK)
    return executor


def live_position(**changes):
    pos = dict(pool="pool", arm="momentum_fast", name="token", mint="mint", ref=1.0,
               entry=1.0, qty=10.0, peak=1.0, t0=0.0, liq0=1000.0, real=True, usd=10.0,
               real_qty=1000, sol_in=0.01, sol_value=0.01, sol_peak=0.01, sol_target=0.01,
               mem=dict(liq=1000, age=1, pc_m5=1, pc_h1=1))
    pos.update(changes)
    return pos


class LiveTestCase(unittest.TestCase):
    """Tryb live na plikach tymczasowych; bramka L0 otwarta WYŁĄCZNIE w teście."""

    GATE_OPEN = True

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.clock = 100.0
        from tests.ledger_helpers import use_temp_ledger
        use_temp_ledger(self)
        arm = {"momentum_fast": dex_bot.ARMS["momentum_fast"]}
        values = dict(
            STATE_FILE=str(self.dir / "state.json"),
            LIVE_TRADES_FILE=str(self.dir / "live.csv"),
            LIVE_DECISIONS_FILE=str(self.dir / "decisions.jsonl"),
            LIVE_MODE="live", ARMS=arm, TRADE_USD=10.0, TRADE_SOL=0.01, MAX_POSITION_USD=0,
            LIVE_MAX_OPEN=2, MAX_POOL_EXPOSURE_SOL=1.0, MAX_GLOBAL_EXPOSURE_SOL=1.0,
            MAX_ENTRY_SLIPPAGE_PCT=100.0, LIVE_MIN_SOL=0.02, LIVE_MIN_EXIT_SOL=0.005,
            LIVE_EXIT_RECHECK_SEC=60.0, MAX_LIVE_LOSS_SOL=10.0, MAX_DAILY_LOSS_SOL=10.0,
            MAX_LIVE_DRAWDOWN_SOL=10.0, memory=None, ai_advisor=None, record_execution=None,
        )
        patches = [patch.object(dex_bot, name, value) for name, value in values.items()]
        patches += [
            patch.object(dex_bot, "entry_signal", return_value=True),
            patch.object(dex_bot.time, "sleep"),
            patch.object(dex_bot.live_gate, "LIVE_ENTRIES_APPROVED", self.GATE_OPEN),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.executor = fake_executor()
        self.engine = self.start()

    def start(self):
        """Nowy proces bota na tych samych plikach."""
        engine = dex_bot.Engine(now=lambda: self.clock, executor=self.executor)
        for name, value in (("_risk_mult", 1.0), ("_is_live_arm", True),
                            ("_adaptive_allocation_for_arm", 1.0),
                            ("_adaptive_allowed_arms", {"momentum_fast"})):
            patcher = patch.object(engine, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(engine, "_record_ml_decision")
        self.ml = patcher.start()
        self.addCleanup(patcher.stop)
        return engine

    def enter(self, pool="pool", engine=None):
        (engine or self.engine)._entries(pool, dict(POOL))

    def decisions(self):
        path = self.dir / "decisions.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def statuses(self):
        return [d["status"] for d in self.decisions()]

    def state(self):
        return json.loads((self.dir / "state.json").read_text(encoding="utf-8"))

    def hold(self, **changes):
        """Istniejąca pozycja LIVE zapisana na dysku."""
        self.engine.pos[KEY] = live_position(**changes)
        self.assertTrue(self.engine._save())
        return self.engine.pos[KEY]
