import os
import tempfile
import unittest

import live_stage as ls


def caps(t=1.0, m=9, l=1.0, d=1.0):
    return ls.StageCaps(t, m, l, d)


class StageTests(unittest.TestCase):
    def state(self):
        d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, "stage.json")
        return ls.StageState(self.path)

    def test_effective_limits_min(self):
        e = ls.effective_limits(1, caps())          # env looser -> stage wins
        self.assertEqual(e, ls.STAGES[1])
        e = ls.effective_limits(1, caps(t=0.01))    # env tighter -> env wins
        self.assertEqual(e.trade_sol, 0.01)

    def test_env_zero_falls_back_to_stage_cap(self):
        e = ls.effective_limits(1, ls.StageCaps(0, -1, None, 0))
        self.assertEqual(e, ls.STAGES[1])

    def test_unknown_stage_raises(self):
        with self.assertRaises(ValueError):
            ls.effective_limits(99, caps())

    def test_streak_resets_on_unclean_trade(self):
        s = self.state()
        for _ in range(5):
            s.record_trade(True)
        s.record_trade(False)
        self.assertEqual(s.clean_streak, 0)

    def test_promotion_suggested_after_n_clean(self):
        s = self.state()
        for _ in range(19):
            s.record_trade(True)
        self.assertFalse(s.promotion_suggested())
        s.record_trade(True)
        self.assertTrue(s.promotion_suggested())

    def test_confirm_promotion_moves_up_and_resets(self):
        s = self.state()
        for _ in range(20):
            s.record_trade(True)
        self.assertTrue(s.confirm_promotion())
        self.assertEqual((s.stage, s.clean_streak), (2, 0))

    def test_confirm_when_not_suggested_is_noop(self):
        s = self.state()
        self.assertFalse(s.confirm_promotion())
        self.assertEqual(s.stage, 1)

    def test_no_promotion_past_top_stage(self):
        s = self.state()
        s.stage = max(ls.STAGES)
        for _ in range(20):
            s.record_trade(True)
        self.assertFalse(s.promotion_suggested())
        self.assertFalse(s.confirm_promotion())

    def test_demote_floor_at_1(self):
        s = self.state()
        s.stage = 2
        s.demote("x")
        s.demote("y")
        self.assertEqual(s.stage, 1)
        self.assertEqual(len(s.history), 2)

    def test_corrupt_file_starts_at_stage_1(self):
        s = self.state()
        with open(self.path, "w") as f:
            f.write("{nope")
        self.assertEqual(ls.StageState(self.path).stage, 1)

    def test_unknown_stage_in_file_clamps_to_1(self):
        s = self.state()
        with open(self.path, "w") as f:
            f.write('{"stage": 99, "clean_streak": 3}')
        self.assertEqual(ls.StageState(self.path).stage, 1)

    def test_state_roundtrip(self):
        s = self.state()
        s.stage, s.clean_streak = 2, 7
        s.save()
        r = ls.StageState(self.path)
        self.assertEqual((r.stage, r.clean_streak), (2, 7))


if __name__ == "__main__":
    unittest.main()
