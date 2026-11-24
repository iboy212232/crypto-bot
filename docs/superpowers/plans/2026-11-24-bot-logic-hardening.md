# Bot Logic Hardening and Readability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix safe, evidence-backed logic bugs in the live risk lifecycle, pin existing bot behavior with tests, then improve readability without changing trading behavior.

**Architecture:** Keep `dex_bot.py` as the runtime entry point. Add focused characterization tests under `tests/`, fix only behavior that contradicts documented safety rules, and extract small pure helpers for duplicated statistics. No module split in this pass.

**Tech Stack:** Python 3.11+, `unittest`, `unittest.mock`, SQLite, existing bot modules.

**Spec:** `docs/reports/ISSUE_1.md`, `LIVE.md` section 9, and the user request from 2026-11-24.

## Global Constraints

- Default mode stays paper (`LIVE_MODE=off`).
- Do not change strategy parameters (`ARMS`) or entry thresholds.
- Do not change the one-arm-per-token policy.
- Every production change must have a test that failed first.
- LIVE changes must fail closed.
- Preserve `dex_state.json`, `dex_memory.jsonl`, and trade CSVs.

## Review Focus

- A daily loss halt must clear on a new day; net-loss and drawdown halts must persist.
- A halted bot must still manage and close existing live positions.
- Live entries must be blocked immediately when any hard loss limit is exceeded, even between `live_tick()` calls.
- Tests must not write observation schedules to the user's real ML database.
- Statistics used by `champion()` and `report()` must remain identical.

---

### Task 1: Characterization tests for core bot logic

**Files:**
- Create: `tests/test_bot_logic.py`

**Interfaces:**
- Consumes: `dex_bot.entry_signal`, `dex_bot.Engine`, `dex_bot.ARMS`, `dex_bot.cheap_ok`
- Produces: regression tests for entry signals, risk multiplier caps, exit reasons, and champion selection.

- [x] **Step 1: Write failing tests that describe current intended behavior**

```python
import unittest
from unittest.mock import patch

import dex_bot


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

    def test_dip_requires_rebound_and_rejects_gmgn_style(self):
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
        with patch.object(dex_bot, "memory", None), patch.object(dex_bot, "ai_advisor", None):
            self.assertLessEqual(engine._risk_mult("momentum_fast", arm, rich), dex_bot.MAX_RISK_MULT)

    def test_memory_or_ai_errors_do_not_break_sizing(self):
        engine = dex_bot.Engine(persist=False)
        arm = dict(dex_bot.ARMS["momentum_fast"])
        with patch.object(dex_bot, "memory") as memory, patch.object(dex_bot, "ai_advisor") as advisor:
            memory.pattern.side_effect = RuntimeError("db")
            advisor.confidence.side_effect = RuntimeError("ai")
            self.assertGreaterEqual(engine._risk_mult("momentum_fast", arm, pool()), 1.0)


class ExitRuleTests(unittest.TestCase):
    def _open(self, engine, arm="momentum_fast", ref=1.0):
        engine.pos["pool-1|" + arm] = dict(
            pool="pool-1", arm=arm, name="Token", mint="mint-1", ref=ref,
            entry=ref, qty=10.0, peak=ref, t0=engine.now(), liq0=50_000.0,
            real=False, usd=10.0, risk=1.0, sol_target=0.05,
            mem=dict(liq=50_000.0, age=30.0, pc_m5=1.0, pc_h1=1.0),
        )

    def test_time_exit_wins(self):
        engine = dex_bot.Engine(persist=False)
        with patch.object(engine, "now", return_value=10_000.0):
            self._open(engine)
            engine._close_position = unittest.mock.MagicMock()
            engine._manage("pool-1|momentum_fast", pool(price=1.0, liq=50_000.0))
            self.assertEqual(engine._close_position.call_args.args[3], "czas")

    def test_liquidity_collapse_and_stop_and_target(self):
        engine = dex_bot.Engine(persist=False)
        with patch.object(engine, "now", return_value=1.0):
            self._open(engine)
            engine._close_position = unittest.mock.MagicMock()
            engine._manage("pool-1|momentum_fast", pool(price=1.0, liq=20_000.0))
            self.assertEqual(engine._close_position.call_args.args[3], "liq-collapse")
            engine._manage("pool-1|momentum_fast", pool(price=0.89, liq=50_000.0))
            self.assertEqual(engine._close_position.call_args.args[3], "stop")
            engine._manage("pool-1|momentum_fast", pool(price=1.10, liq=50_000.0))
            self.assertEqual(engine._close_position.call_args.args[3], "target")


class ChampionTests(unittest.TestCase):
    def test_champion_requires_min_samples_and_positive_median(self):
        engine = dex_bot.Engine(persist=False)
        engine.trades = [
            dict(arm="momentum_fast", pnl_pct=5.0) for _ in range(dex_bot.MIN_N)
        ]
        self.assertEqual(engine.champion(), "momentum_fast")
        engine.trades = engine.trades[:-1]
        self.assertIsNone(engine.champion())
```

- [x] **Step 2: Run the tests and confirm they pass against current behavior**

Run: `$env:PYTHONPATH="."; python -m unittest tests.test_bot_logic -v`
Expected: PASS. These are characterization tests, so they must pass without production changes. If one fails, the test is wrong or a real bug was found; record a ruling before changing production code.

- [x] **Step 3: Commit**

```powershell
git add tests/test_bot_logic.py
git commit -m "test: characterize core bot entry, risk, exit, and champion logic"
```

---

### Task 2: Clear daily halts on a new day

**Files:**
- Modify: `dex_bot.py` (`_load`, `_enforce_limits`)
- Test: `tests/test_bot_logic.py`

**Interfaces:**
- Consumes: `Engine.halted`, `Engine.day`, `Engine.day_loss`, `Engine.live_net`, `Engine.live_peak`
- Produces: `Engine.halted` is false on a new day unless a net-loss or drawdown limit still applies.

- [x] **Step 1: Write the failing tests**

Add to `tests/test_bot_logic.py`:

```python
import datetime as dt
import json
import tempfile
from pathlib import Path


class HaltLifecycleTests(unittest.TestCase):
    def test_daily_halt_clears_on_new_day(self):
        engine = dex_bot.Engine(persist=False)
        engine.day = dt.date.today() - dt.timedelta(days=1)
        engine.day_loss = dex_bot.MAX_DAILY_LOSS_SOL
        engine.halted = True
        engine.live_net = 0.0
        engine.live_peak = 0.0
        with patch.object(engine, "_close_all_live"):
            engine._enforce_limits()
        self.assertFalse(engine.halted)
        self.assertEqual(engine.day_loss, 0.0)

    def test_net_loss_halt_survives_new_day(self):
        engine = dex_bot.Engine(persist=False)
        engine.day = dt.date.today() - dt.timedelta(days=1)
        engine.day_loss = dex_bot.MAX_DAILY_LOSS_SOL
        engine.halted = True
        engine.live_net = -dex_bot.MAX_LIVE_LOSS_SOL
        engine.live_peak = 0.0
        with patch.object(engine, "_close_all_live"):
            engine._enforce_limits()
        self.assertTrue(engine.halted)

    def test_load_clears_daily_halt_after_day_change(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state.json"
            state.write_text(json.dumps({
                "pos": {}, "done": [], "live_net": 0.0, "live_peak": 0.0,
                "day_loss": dex_bot.MAX_DAILY_LOSS_SOL, "halted": True,
                "day": (dt.date.today() - dt.timedelta(days=1)).isoformat(),
            }), encoding="utf-8")
            with (
                patch.object(dex_bot, "STATE_FILE", str(state)),
                patch.object(dex_bot, "TRADES_FILE", str(Path(directory) / "trades.csv")),
            ):
                engine = dex_bot.Engine(persist=True)
        self.assertFalse(engine.halted)
        self.assertEqual(engine.day, dt.date.today())
```

- [x] **Step 2: Run the tests and confirm they fail**

Run: `$env:PYTHONPATH="."; python -m unittest tests.test_bot_logic.HaltLifecycleTests -v`
Expected: FAIL for at least the daily-halt tests because `halted` stays true.

- [x] **Step 3: Implement the minimal fix**

In `Engine._load`, when the saved day differs from today, set `halted = False` after resetting `day_loss`. Net-loss and drawdown limits will re-halt on the next `_enforce_limits()` call.

In `Engine._enforce_limits`, when the day changes, set `halted = False` before re-evaluating all limits.

- [x] **Step 4: Run tests**

Run: `$env:PYTHONPATH="."; python -m unittest tests.test_bot_logic -v`
Expected: PASS.

- [x] **Step 5: Commit**

```powershell
git add dex_bot.py tests/test_bot_logic.py
git commit -m "fix: reset daily live halt on a new day"
```

---

### Task 3: Keep managing live positions while halted

**Files:**
- Modify: `dex_bot.py` (`live_tick`)
- Test: `tests/test_bot_logic.py`

**Interfaces:**
- Consumes: `Engine.live_tick`, `Engine.halted`, `Engine.pos`
- Produces: `live_tick` never skips exit management for an existing real position.

- [x] **Step 1: Write the failing test**

```python
class HaltedLiveTickTests(unittest.TestCase):
    def test_halted_bot_still_manages_real_positions(self):
        engine = dex_bot.Engine(persist=False, executor=object())
        engine.halted = True
        engine.pos["pool-1|momentum_fast"] = {"pool": "pool-1", "real": True}
        with (
            patch.object(engine, "_enforce_limits"),
            patch.object(engine, "_manage_live") as manage,
            patch.object(engine, "_save"),
            patch.object(dex_bot, "LIVE_MODE", "live"),
        ):
            engine.live_tick()
        manage.assert_called_once()
```

- [x] **Step 2: Run the test and confirm it fails**

Run: `$env:PYTHONPATH="."; python -m unittest tests.test_bot_logic.HaltedLiveTickTests -v`
Expected: FAIL because `live_tick` returns immediately when `halted` is true.

- [x] **Step 3: Remove the early return**

Delete the `if self.halted: return` branch in `live_tick`. `_enforce_limits` already blocks new entries through `_entries`, and `_manage_live` only exits positions.

- [x] **Step 4: Run tests**

Run: `$env:PYTHONPATH="."; python -m unittest tests.test_bot_logic -v`
Expected: PASS.

- [x] **Step 5: Commit**

```powershell
git add dex_bot.py tests/test_bot_logic.py
git commit -m "fix: keep managing live positions after a hard halt"
```

---

### Task 4: Central live risk gate

**Files:**
- Modify: `dex_bot.py` (`Engine._live_risk_ok`, `Engine._entries`)
- Test: `tests/test_bot_logic.py`

**Interfaces:**
- Consumes: `Engine.halted`, `Engine.live_net`, `Engine.day_loss`, `Engine.live_peak`
- Produces: `Engine._live_risk_ok() -> bool` used before any real entry.

- [x] **Step 1: Write the failing tests**

```python
class LiveRiskGateTests(unittest.TestCase):
    def test_gate_blocks_each_hard_limit(self):
        engine = dex_bot.Engine(persist=False)
        engine.halted = False
        engine.live_net = 0.0
        engine.day_loss = 0.0
        engine.live_peak = 0.0
        self.assertTrue(engine._live_risk_ok())
        engine.halted = True
        self.assertFalse(engine._live_risk_ok())
        engine.halted = False
        engine.live_net = -dex_bot.MAX_LIVE_LOSS_SOL
        self.assertFalse(engine._live_risk_ok())
        engine.live_net = 0.0
        engine.day_loss = dex_bot.MAX_DAILY_LOSS_SOL
        self.assertFalse(engine._live_risk_ok())
        engine.day_loss = 0.0
        engine.live_peak = dex_bot.MAX_LIVE_DRAWDOWN_SOL
        self.assertFalse(engine._live_risk_ok())
```

- [x] **Step 2: Run the test and confirm it fails**

Run: `$env:PYTHONPATH="."; python -m unittest tests.test_bot_logic.LiveRiskGateTests -v`
Expected: FAIL with `AttributeError` because `_live_risk_ok` does not exist.

- [x] **Step 3: Implement the gate and use it in `_entries`**

```python
def _live_risk_ok(self):
    if self.halted:
        return False
    if self.live_net <= -MAX_LIVE_LOSS_SOL:
        return False
    if MAX_DAILY_LOSS_SOL > 0 and self.day_loss >= MAX_DAILY_LOSS_SOL:
        return False
    if MAX_LIVE_DRAWDOWN_SOL > 0 and (self.live_peak - self.live_net) >= MAX_LIVE_DRAWDOWN_SOL:
        return False
    return True
```

Replace the inline `self.live_net > -MAX_LIVE_LOSS_SOL and not self.halted` checks in `_entries` with `self._live_risk_ok()`.

- [x] **Step 4: Run tests**

Run: `$env:PYTHONPATH="."; python -m unittest tests.test_bot_logic -v`
Expected: PASS.

- [x] **Step 5: Commit**

```powershell
git add dex_bot.py tests/test_bot_logic.py
git commit -m "fix: enforce all hard live limits before live entries"
```

---

### Task 5: Stop tests from writing to the real ML database

**Files:**
- Modify: `tests/test_stage7_integration.py`
- Cleanup: remove only test rows with `rejection_id='rid'` from `ml/data/ml_events.sqlite3`

- [x] **Step 1: Patch scheduling in rejection tests**

In `test_full_flow_cheap_filter_records_rejection` and
`test_safety_failure_records_rejection_and_removes_pool`, patch
`dex_bot.schedule_from_rejection` in the same context manager as
`dex_bot.record_rejection` so tests never touch the user database.

- [x] **Step 2: Run the tests**

Run: `$env:PYTHONPATH="."; python -m unittest tests.test_stage7_integration -v`
Expected: PASS.

- [x] **Step 3: Verify no new `rid` rows appear**

Run a read-only SQLite check before and after the tests. Existing four
`observation_schedules` rows with `rejection_id='rid'` may be removed because
they are test artifacts, not user observations.

- [x] **Step 4: Commit**

```powershell
git add tests/test_stage7_integration.py
git commit -m "test: keep rejection integration tests out of the real database"
```

---

### Task 6: Readability without behavior change

**Files:**
- Modify: `dex_bot.py`
- Test: existing suites plus `tests/test_bot_logic.py`

**Interfaces:**
- Consumes: `Engine.trades`, `Engine.watch`, `Engine.pos`, `ARMS`
- Produces: `Engine._arm_stats(arm)` used by both `champion()` and `report()`.

- [x] **Step 1: Add a failing consistency test**

```python
class ReportChampionConsistencyTests(unittest.TestCase):
    def test_report_uses_same_champion_as_champion_method(self):
        engine = dex_bot.Engine(persist=False)
        engine.trades = [
            dict(arm="momentum_fast", pnl_pct=2.0) for _ in range(dex_bot.MIN_N)
        ]
        with patch("dex_bot.log.info") as info:
            engine.report()
        self.assertEqual(engine.champion(), "momentum_fast")
        self.assertIn("champion: momentum_fast", info.call_args.args[0])
```

- [x] **Step 2: Run it and record the current result**

Run: `$env:PYTHONPATH="."; python -m unittest tests.test_bot_logic.ReportChampionConsistencyTests -v`

If it passes, it is a characterization test for the extraction. If it fails,
fix the inconsistency before extracting.

- [x] **Step 3: Extract the shared statistics**

Add `Engine._arm_stats(arm)` returning `(count, avg, median, win_rate, worst)`
from the last `WINDOW` trades. Use it in both `champion()` and `report()`.
No thresholds or formulas change.

- [x] **Step 4: Fix misleading comments and simplify safe loops**

- Change the `_entries` comment from “Paper arms remain parallel” to the actual
  one-arm-per-pool policy.
- Compute `done = self.done_pools()` once per `scan()` call.
- Remove the redundant `hasattr(self, "_copy_trader")` block in `copy_tick`.
- Add docstrings to `_risk_mult`, `_adaptive_allowed_arms`, `_sol_ok`,
  `_enforce_limits`, `_close_all_live`, `_load`, and `_save`.

- [x] **Step 5: Run all tests**

```powershell
$env:PYTHONPATH="."
python -m unittest tests.test_bot_logic tests.test_stage7_integration tests.test_entry_slippage -v
python -m unittest discover -s tests
python -m unittest discover -s ml/tests
```

Expected: runtime suite green; ML suite green with optional skips.

- [x] **Step 6: Commit**

```powershell
git add dex_bot.py tests/test_bot_logic.py
git commit -m "refactor: clarify bot statistics and comments without changing behavior"
```

---

### Task 7: Update LIVE reset documentation

**Files:**
- Modify: `LIVE.md`

- [x] **Step 1: Make the reset snippet clear all halt state**

Update the kill-switch reset snippet to zero `live_net`, `live_peak`, and
`day_loss`, and set `halted` to `False`. Add one sentence that resetting is a
conscious decision after reviewing `dex_live_trades.csv`.

- [x] **Step 2: Verify links and Markdown**

Run the existing link checker, if present in temp tooling, or manually inspect
relative links. Expected: no broken local links.

- [x] **Step 3: Commit**

```powershell
git add LIVE.md
git commit -m "docs: document complete kill-switch reset"
```

---

## Self-Review

- Daily halt reset: Task 2.
- Net/drawdown halt persistence: Task 2.
- Halted positions still managed: Task 3.
- Immediate hard-limit gate: Task 4.
- Test database isolation: Task 5.
- Readability and duplicate statistics: Task 6.
- Reset documentation: Task 7.
- No strategy parameter or entry-threshold changes.
