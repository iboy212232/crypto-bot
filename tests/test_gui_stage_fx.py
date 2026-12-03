import json
import os
import tempfile
import unittest
from unittest.mock import patch

import live_stage
import shadow
from gui import app


class PayloadTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.stage_file = os.path.join(d.name, "stage.json")

    def cfg(self, **kv):
        env = {"DEX_LIVE_STAGE_FILE": self.stage_file}
        env.update(kv)
        return patch.object(app, "config_get", lambda k, default="": env.get(k, default))

    def test_fx_payload_passthrough(self):
        with patch.object(app.fx, "get_rates", return_value={"sol_usd": 1.0}):
            self.assertEqual(app._fx_payload(), {"sol_usd": 1.0})

    def test_shadow_payload_empty_file(self):
        with patch.object(shadow, "SHADOW_FILE", os.path.join(self.dir, "none.jsonl")):
            p = app._shadow_payload()
        self.assertEqual((p["n"], p["recent"]), (0, []))

    def test_stage_payload_disabled_when_ladder_off(self):
        with self.cfg():
            self.assertEqual(app._stage_payload(), {"enabled": False})

    def test_stage_payload_reports_suggestion(self):
        st = live_stage.StageState(self.stage_file)
        st.clean_streak = 20
        st.save()
        with self.cfg(LIVE_STAGE="1"):
            p = app._stage_payload()
        self.assertEqual((p["enabled"], p["stage"], p["promotion_suggested"]), (True, 1, True))
        self.assertEqual(p["caps"]["trade_sol"], live_stage.STAGES[1].trade_sol)

    def test_promote_noop_when_not_suggested(self):
        with self.cfg(LIVE_STAGE="1"):
            r = app._promote_stage()
        self.assertEqual((r["ok"], r["stage"]), (False, 1))

    def test_promote_moves_stage_when_suggested(self):
        st = live_stage.StageState(self.stage_file)
        st.clean_streak = 20
        st.save()
        with self.cfg(LIVE_STAGE="1"):
            r = app._promote_stage()
        self.assertEqual((r["ok"], r["stage"]), (True, 2))
        self.assertEqual(live_stage.StageState(self.stage_file).stage, 2)

    def test_promote_when_ladder_off(self):
        with self.cfg():
            self.assertFalse(app._promote_stage()["ok"])


if __name__ == "__main__":
    unittest.main()
