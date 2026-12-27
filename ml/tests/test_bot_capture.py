import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dex_bot


class BotCaptureTests(unittest.TestCase):
    def setUp(self):
        # The local adaptive profile (database) narrows the arms; the test should be independent of it.
        p = patch("dex_bot.PAPER_ADAPTIVE_MODE", False)
        p.start()
        self.addCleanup(p.stop)

    def test_bot_capture_uses_feature_mapper_without_loading_training_stack(self):
        engine = dex_bot.Engine(now=lambda: 123.0, persist=False)
        position = {"arm": "momentum_fast", "mint": "mint", "name": "token"}
        pool = {
            "liq": 12000, "age": 10, "pc_m5": 6, "pc_h1": 18,
            "price": 0.00001, "buys": 9, "sells": 3,
            "buyers": 7, "sellers": 2,
            "_source": "geckoterminal", "_flow_window": "m5",
        }
        with patch.object(dex_bot, "record_decision", return_value="decision-0") as record, \
             patch.object(dex_bot, "record_entry_audit") as audit:
            with patch("ml.ml_base.shadow.on_paper_decision") as shadow:
                engine._record_ml_decision(position, pool)
        self.assertEqual(position["decision_id"], "decision-0")
        features = record.call_args.args[1]
        self.assertEqual(features["liquidity_usd"], 12000)
        self.assertEqual(record.call_args.kwargs["ts"], 123.0)
        self.assertEqual(audit.call_args.args[0], "decision-0")
        self.assertEqual(audit.call_args.args[1]["pool_condition"], "uptrend")
        shadow.assert_called_once()
        self.assertEqual(shadow.call_args.args[0], "decision-0")
        self.assertEqual(shadow.call_args.args[1], features)

    def test_storage_failure_does_not_abort_entry_capture_call(self):
        engine = dex_bot.Engine(persist=False)
        position = {"arm": "momentum_fast", "mint": "mint", "name": "token"}
        pool = {
            "liq": 12000, "age": 10, "pc_m5": 6, "pc_h1": 8,
            "price": 0.00001, "buys": 9, "sells": 3,
            "buyers": 7, "sellers": 2,
            "_source": "geckoterminal", "_flow_window": "m5",
        }
        with patch.object(dex_bot, "record_decision", side_effect=OSError("disk full")):
            engine._record_ml_decision(position, pool)
        self.assertNotIn("decision_id", position)

    def test_shadow_prediction_failure_does_not_undo_recorded_decision(self):
        engine = dex_bot.Engine(persist=False)
        position = {"arm": "momentum_fast", "mint": "mint", "name": "token"}
        pool = {
            "liq": 12000, "age": 10, "pc_m5": 6, "pc_h1": 8,
            "price": 0.00001, "buys": 9, "sells": 3,
            "buyers": 7, "sellers": 2,
            "_source": "geckoterminal", "_flow_window": "m5",
        }
        with patch.object(dex_bot, "record_decision", return_value="decision-safe"), \
             patch.object(dex_bot, "record_entry_audit"), \
             patch("ml.ml_base.shadow.on_paper_decision", side_effect=RuntimeError("model error")):
            engine._record_ml_decision(position, pool)
        self.assertEqual(position["decision_id"], "decision-safe")

    def test_accepted_paper_entry_records_and_persists_its_decision_id(self):
        engine = dex_bot.Engine(now=lambda: 123.0, persist=False)
        pool = {
            "mint": "mint", "name": "token",
            "liq": 12000, "age": 10, "pc_m5": 6, "pc_h1": 12,
            "price": 0.00001, "buys": 9, "sells": 3,
            "buyers": 7, "sellers": 2,
            "_source": "geckoterminal", "_flow_window": "m5",
        }
        arm = {
            "momentum_fast": {
                "kind": "momentum", "m5": 5, "h1": 10,
                "ratio": 1, "buyers": 1,
            },
        }
        with patch.object(dex_bot, "ARMS", arm), \
             patch.object(dex_bot, "entry_signal", return_value=True), \
             patch.object(dex_bot, "memory", None), \
             patch.object(dex_bot, "record_decision", return_value="decision-3") as record, \
             patch.object(dex_bot, "record_entry_audit"), \
             patch("ml.ml_base.shadow.on_paper_decision"), \
             patch("dex_bot.record_strategy_signal"), \
             patch.object(dex_bot, "get_json", return_value=None), \
             patch("dex_bot.MAX_ENTRY_SLIPPAGE_PCT", 100.0):
            engine._entries("pool", pool)
        position = engine.pos["pool|momentum_fast"]
        self.assertEqual(position["decision_id"], "decision-3")
        self.assertEqual(record.call_args.args[0], "mint")

    def test_decision_id_is_stored_and_restored_with_position(self):
        from tests.ledger_helpers import use_temp_ledger
        use_temp_ledger(self)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            state_path = Path(directory) / "state.json"
            with patch.object(dex_bot, "STATE_FILE", str(state_path)):
                engine = dex_bot.Engine(persist=True)
                engine.pos["pool|momentum_fast"] = {
                    "pool": "pool", "arm": "momentum_fast", "decision_id": "decision-1",
                }
                engine._save()
                restored = dex_bot.Engine(persist=True)
                self.assertEqual(
                    restored.pos["pool|momentum_fast"]["decision_id"], "decision-1"
                )

    def test_paper_close_labels_final_net_pnl_once(self):
        engine = dex_bot.Engine(now=lambda: 200.0, persist=False)
        position = {
            "arm": "momentum_fast", "name": "test", "mint": "mint",
            "qty": 1_000_000, "usd": 10, "liq0": 20_000,
            "entry": 0.00001, "decision_id": "decision-2", "real": False,
        }
        with patch.object(dex_bot, "memory", None), patch.object(
            dex_bot, "label_outcome"
        ) as label, patch.object(dex_bot, "record_exit_audit") as audit, \
             patch("ml.ml_base.shadow.on_paper_outcome") as learned:
            engine._close_position("pool|momentum_fast", position,
                                   {"price": 0.000012, "liq": 20_000}, "target", 1)
        row = engine.trades[-1]
        label.assert_called_once_with("decision-2", row["pnl_pct"], "target")
        self.assertEqual(audit.call_args.args[0], "decision-2")
        self.assertEqual(audit.call_args.args[1]["exit_reason"], "target")
        learned.assert_called_once_with("decision-2")

    def test_live_position_is_never_labeled_as_paper(self):
        engine = dex_bot.Engine(now=lambda: 200.0, persist=False)
        position = {
            "arm": "momentum_fast", "name": "live", "mint": "mint",
            "sol_in": 0.1, "pnl_sol": 0.01, "decision_id": "should-not-label",
            "real": True,
        }
        with patch.object(dex_bot, "memory", None), patch.object(
            dex_bot, "label_outcome"
        ) as label, patch.object(dex_bot, "record_exit_audit") as audit, \
             patch("ml.ml_base.shadow.on_paper_outcome") as learned:
            engine._close_position("pool|momentum_fast", position, None, "target", 1)
        label.assert_not_called()
        learned.assert_not_called()
        audit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
