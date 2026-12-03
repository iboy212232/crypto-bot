import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import dex_bot
import live_stage
from tests.live_helpers import KEY, LiveTestCase


class StageWiringTests(LiveTestCase):
    def stage(self, n=2):
        st = live_stage.StageState(str(self.dir / "stage.json"))
        st.stage = n
        self.engine._stage = st
        return st

    def test_ladder_off_leaves_limits_unchanged(self):
        before = (dex_bot.TRADE_SOL, dex_bot.LIVE_MAX_OPEN, dex_bot.MAX_LIVE_LOSS_SOL)
        self.assertIsNone(self.engine._stage)
        self.engine._stage_demote("x")
        self.engine._stage_trade(True)
        self.assertEqual(before, (dex_bot.TRADE_SOL, dex_bot.LIVE_MAX_OPEN, dex_bot.MAX_LIVE_LOSS_SOL))

    def test_stage_1_applies_caps(self):
        loose = live_stage.StageCaps(1.0, 9, 9.0, 9.0)
        with patch.object(dex_bot, "_ENV_CAPS", loose):
            dex_bot._apply_stage(1)
        s1 = live_stage.STAGES[1]
        self.assertEqual((dex_bot.TRADE_SOL, dex_bot.LIVE_MAX_OPEN, dex_bot.MAX_LIVE_LOSS_SOL,
                          dex_bot.MAX_LIVE_DRAWDOWN_SOL), tuple(s1))

    def test_env_can_only_tighten(self):
        with patch.object(dex_bot, "_ENV_CAPS", live_stage.StageCaps(0.01, 1, 0.02, 0.01)):
            dex_bot._apply_stage(3)
        self.assertEqual((dex_bot.TRADE_SOL, dex_bot.MAX_LIVE_LOSS_SOL), (0.01, 0.02))

    def test_unknown_stage_exits_at_startup(self):
        env = dict(os.environ, LIVE_STAGE="99")
        r = subprocess.run([sys.executable, "-c", "import dex_bot"], env=env,
                           capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("LIVE_STAGE", r.stderr + r.stdout)

    def test_hard_limit_breach_demotes(self):
        st = self.stage(2)
        self.engine.live_net = -100.0
        self.engine._enforce_limits()
        self.assertEqual(st.stage, 1)

    def test_clean_live_close_records_clean_trade(self):
        st = self.stage(1)
        pos = self.hold()
        self.assertIsNotNone(self.engine._live_sell(pos, "tp"))
        self.assertEqual(st.clean_streak, 1)

    def test_failed_sell_resets_streak_and_demotes(self):
        st = self.stage(2)
        st.clean_streak = 5
        pos = self.hold()
        self.executor.sell_all.side_effect = RuntimeError("boom")
        self.engine._live_sell(pos, "tp")
        self.assertEqual((st.clean_streak, st.stage), (0, 1))


if __name__ == "__main__":
    unittest.main()
