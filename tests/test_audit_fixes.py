"""Audit fixes: reading a zero balance, the needs-review flag after a ledger error, stage promotion from the dashboard."""

from types import SimpleNamespace
from unittest.mock import patch

import live_stage
from gui import app as gui_app
from tests.live_helpers import KEY, LiveTestCase


class MissingTokensTests(LiveTestCase):
    def test_single_zero_read_does_not_book_a_loss(self):
        self.hold()
        self.executor.token_balance.return_value = 0
        self.engine._live_missing(KEY, self.engine.pos[KEY])
        self.assertIn(KEY, self.engine.pos)
        self.assertEqual(self.engine.live_net, 0.0)

    def test_balance_back_clears_the_marker(self):
        self.hold()
        self.executor.token_balance.return_value = 0
        self.engine._manage_live(KEY, self.engine.pos[KEY])
        self.assertIn("missing_since", self.engine.pos[KEY])
        self.executor.token_balance.return_value = 1000
        self.executor.quote.return_value = {"out_amount": 10_000_000}
        self.clock += 5
        self.engine._manage_live(KEY, self.engine.pos[KEY])
        self.assertNotIn("missing_since", self.engine.pos[KEY])

    def test_zero_that_lasts_books_the_loss(self):
        self.hold()
        self.executor.token_balance.return_value = 0
        self.engine._live_missing(KEY, self.engine.pos[KEY])
        self.clock += 5
        self.engine._live_missing(KEY, self.engine.pos[KEY])
        self.assertAlmostEqual(self.engine.live_net, -0.01)


class LedgerCloseFailureTests(LiveTestCase):
    def test_sale_with_failing_ledger_close_keeps_the_review_flag(self):
        pos = self.hold(position_id=None)
        pos["position_id"] = "p1"
        with patch.object(self.engine.ledger, "close_position", side_effect=RuntimeError("disk")), \
                patch.object(self.engine.ledger, "mark_closing"), \
                patch.object(self.engine.ledger, "prepare_execution",
                             return_value=SimpleNamespace(may_submit=True)), \
                patch.object(self.engine.ledger, "update_execution"):
            result = self.engine._live_sell(pos, "tp")
        self.assertIsNone(result)
        self.assertEqual(pos["sell_unresolved"]["status"], "needs_review")
        self.assertIn(KEY, self.engine.pos)


class StageReloadTests(LiveTestCase):
    def test_promotion_written_by_the_panel_survives_the_next_bot_save(self):
        path = str(self.dir / "stage.json")
        bot = live_stage.StageState(path)
        bot.save()
        self.engine._stage = bot
        panel = live_stage.StageState(path)
        panel.clean_streak = 20
        self.assertTrue(panel.confirm_promotion())
        panel.save()
        self.engine._stage_trade(True)
        self.assertEqual(live_stage.StageState(path).stage, 2)


class HostDenyTests(LiveTestCase):
    def test_negative_content_length_is_rejected(self):
        h = SimpleNamespace(headers={"Content-Length": "-5"}, close_connection=False)
        with self.assertRaises(ValueError):
            gui_app.Handler._read_small(h)
