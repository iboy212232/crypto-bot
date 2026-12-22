"""Stage 6 — GUI/API observability and controls. OFFLINE / MOCK ONLY.

No test starts the HTTP server, opens a socket, signs a transaction or reads a
private key. Handler methods are invoked on a tiny in-memory double.
"""

import io
import json
import os
import tempfile
import unittest
from unittest import mock

from ml.ml_base import copy_live as cl
from ml.ml_base import copy_trading as ct
from ml.ml_base.copy_trading import (
    CopyWatchlist, copy_observability_snapshot, get_copy_module_status,
    set_copy_module_status, set_copy_wallet_status,
)


WALLET = "Wallet1111111111111111111111111111111111111"


class FakeHandler:
    """Minimal BaseHTTPRequestHandler double: captures _json output."""

    def __init__(self, path, payload=None, headers=None):
        self.path = path
        body = json.dumps(payload or {}).encode("utf-8")
        if headers is None:
            headers = {"X-GUI": "1", "Content-Length": str(len(body))}
        self.headers = headers
        self.rfile = io.BytesIO(body)
        self.replies = []

    def _auth_ok(self, *, write=False):
        return True

    def _json(self, obj, code=200):
        self.replies.append((obj, code))


class Stage6Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = os.path.join(self.tmp.name, "copy.sqlite3")
        import gui.app as app
        self.app = app

    def tearDown(self):
        self.tmp.cleanup()

    # --- backend-owned module controls -------------------------------------

    def test_unknown_module_status_is_degraded(self):
        s = get_copy_module_status(db_path=self.db)
        self.assertEqual(s["status"], "DEGRADED")
        self.assertEqual(s["detail"], "NO_EXPLICIT_STATUS")

    def test_pause_resume_is_persisted_and_audited(self):
        set_copy_module_status("PAUSED", reason="maintenance", db_path=self.db)
        self.assertEqual(get_copy_module_status(self.db)["status"], "PAUSED")
        set_copy_module_status("ACTIVE", reason="done", db_path=self.db)
        self.assertEqual(get_copy_module_status(self.db)["status"], "ACTIVE")
        import ml.ml_base.store as store
        con = store.connect(self.db)
        try:
            rows = con.execute(
                "SELECT action FROM copy_audit_events WHERE action='COPY_MODULE_STATUS'"
            ).fetchall()
            self.assertEqual(len(rows), 2)
        finally:
            con.close()

    def test_emergency_stop_cannot_be_quietly_resumed(self):
        set_copy_module_status("EMERGENCY", reason="incident", db_path=self.db)
        with self.assertRaises(ValueError):
            set_copy_module_status("ACTIVE", reason="", db_path=self.db)
        self.assertEqual(get_copy_module_status(self.db)["status"], "EMERGENCY")
        with self.assertRaises(ValueError):         # pauza nie może być obejściem
            set_copy_module_status("PAUSED", reason="", db_path=self.db)
        with self.assertRaises(ValueError):
            set_copy_module_status("ACTIVE", db_path=self.db, reset_emergency=True)
        set_copy_module_status("PAUSED", db_path=self.db, reset_emergency=True)
        self.assertEqual(set_copy_module_status("ACTIVE", db_path=self.db)["status"], "ACTIVE")

    def test_wallet_pause_resume_uses_public_address_only(self):
        CopyWatchlist(db_path=self.db).add(WALLET, label="kol")
        set_copy_wallet_status(WALLET, "PAUSED", db_path=self.db)
        self.assertEqual(CopyWatchlist(db_path=self.db).get_entries()[0]["enabled"], 0)
        set_copy_wallet_status(WALLET, "ACTIVE", db_path=self.db)
        self.assertEqual(CopyWatchlist(db_path=self.db).get_entries()[0]["enabled"], 1)
        with self.assertRaises(ValueError):
            set_copy_wallet_status("x", "ACTIVE", db_path=self.db)

    def test_status_setters_reject_live_enable(self):
        for status in ("LIVE", "LIVE_ARMED", "ARMED"):
            with self.assertRaises(ValueError):
                set_copy_module_status(status, db_path=self.db)

    # --- honest observability ----------------------------------------------

    def test_snapshot_has_no_faked_reconciliation_metric(self):
        s = copy_observability_snapshot(db_path=self.db)
        self.assertEqual(s["observed_events"], 0)
        self.assertEqual(s["decisions"], {})
        self.assertIsNone(s["source_events_lag_sec"])
        self.assertIsNone(s["quote_stale_rate"])
        self.assertIsNone(s["reconciliation_mismatch"])

    def test_snapshot_counts_real_live_reconciliations(self):
        import ml.ml_base.store as store
        con = store.connect(self.db)
        try:
            cl._ensure_live_tables(con)
            con.execute(
                "INSERT INTO copy_live_reconciliations "
                "(recon_id,intent_id,signature,expected_qty_raw,actual_qty_raw,"
                " balance_before,balance_after,status,reason_codes,detail,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                ("r1", "i1", None, None, None, None, None,
                 cl.S_RECON_REQUIRED, None, None, 1.0))
            con.commit()
        finally:
            con.close()
        self.assertEqual(
            copy_observability_snapshot(self.db)["reconciliation_mismatch"], 1)

    # --- GUI payload -------------------------------------------------------

    def test_payload_exposes_read_only_observability(self):
        fake_watchlist = mock.Mock()
        fake_watchlist.get_entries.return_value = []
        paper = mock.Mock()
        paper.positions.return_value = []
        paper.fills.return_value = []
        paper.summary.return_value = {"realized_net_pnl_sol": 0.0}
        live = mock.Mock()
        live.health.return_value = {"live_ready": False,
                                    "reasons": ["LIVE_DISABLED"],
                                    "key_status": cl.KEY_STATUS_BLOCKED}
        live.list_orders.return_value = []
        live.list_reconciliations.return_value = []
        kill = mock.Mock()
        kill.is_active.return_value = False
        jup = mock.Mock()
        jup.health.return_value = {"last_status": "OK"}
        with (
            mock.patch.object(self.app, "CopyWatchlist", return_value=fake_watchlist),
            mock.patch.object(ct, "copy_summary", return_value={}),
            mock.patch.object(ct, "list_copy_signals", return_value=[]),
            mock.patch.object(ct, "consensus_signals", return_value=[]),
            mock.patch.object(ct, "get_copy_module_status",
                              return_value={"status": "PAUSED", "detail": None,
                                            "updated_at": 1}),
            mock.patch.object(ct, "copy_observability_snapshot",
                              return_value={"observed_events": 3, "decisions": {}}),
            mock.patch.object(ct, "list_copy_decisions", return_value=[]),
            mock.patch("ml.ml_base.copy_paper.PaperPositionManager",
                       return_value=paper),
            mock.patch.object(cl, "LiveExecutionAdapter", return_value=live),
            mock.patch.object(cl, "LiveKillSwitch", return_value=kill),
            mock.patch("ml.ml_base.jupiter_quote.JupiterQuoteAdapter",
                       return_value=jup),
        ):
            payload = self.app._copy_trading_payload()
        self.assertTrue(payload["available"])
        self.assertEqual(payload["mode"], "PAPER")
        self.assertEqual(payload["live_status"], "LIVE_DISABLED")
        self.assertEqual(payload["module_status"]["status"], "PAUSED")
        self.assertFalse(payload["controls"]["can_enable_live"])
        self.assertEqual(payload["metrics"]["observed_events"], 3)
        self.assertEqual(payload["paper_positions"]["summary"]["realized_net_pnl_sol"], 0.0)
        self.assertNotIn("signer", payload)
        self.assertNotIn("private_key", payload)

    def test_get_route_exposes_copy_trading_payload(self):
        sentinel = {"available": True, "mode": "PAPER"}
        with mock.patch.object(self.app, "_copy_trading_payload", return_value=sentinel):
            handler = FakeHandler("/api/copy_trading")
            self.app.Handler.do_GET(handler)
        self.assertEqual(handler.replies, [(sentinel, 200)])

    # --- POST controls -----------------------------------------------------

    def test_post_rejects_live_enable(self):
        handler = FakeHandler("/api/copy_controls", {"action": "enable_live"})
        with mock.patch.object(ct, "set_copy_module_status") as setter:
            self.app.Handler.do_POST(handler)
        obj, code = handler.replies[0]
        self.assertEqual(code, 400)
        self.assertIn("LIVE", obj["msg"])
        setter.assert_not_called()

    def test_post_requires_gui_header(self):
        handler = FakeHandler("/api/copy_controls", {"action": "pause_module"},
                              headers={})
        with mock.patch.object(ct, "set_copy_module_status") as setter:
            self.app.Handler.do_POST(handler)
        self.assertEqual(handler.replies[0][1], 403)
        setter.assert_not_called()

    def test_post_pause_module(self):
        handler = FakeHandler("/api/copy_controls",
                              {"action": "pause_module", "reason": "test"})
        with mock.patch.object(ct, "set_copy_module_status",
                               return_value={"status": "PAUSED"}) as setter:
            self.app.Handler.do_POST(handler)
        self.assertTrue(handler.replies[0][0]["ok"])
        setter.assert_called_once()
        self.assertEqual(setter.call_args.args[0], "PAUSED")

    def test_post_kill_live_uses_gui_actor(self):
        handler = FakeHandler("/api/copy_controls", {"action": "kill_live"})
        kill = mock.Mock()
        with mock.patch("ml.ml_base.copy_live.LiveKillSwitch", return_value=kill):
            self.app.Handler.do_POST(handler)
        self.assertTrue(handler.replies[0][0]["ok"])
        kill.activate.assert_called_once()
        self.assertEqual(kill.activate.call_args.args[1], "gui")

    def test_gui_has_no_signer_or_key_path(self):
        with open(self.app.__file__, encoding="utf-8") as fh:
            src = fh.read()
        for token in ("Keypair", "load_keypair", "sign_transaction",
                      "VersionedTransaction"):
            self.assertNotIn(token, src, token)
        # The pre-existing setup wizard may write WALLET_PRIVATE_KEY into .env;
        # the new copy controls/observability block must never touch it.
        start = src.find('elif self.path == "/api/copy_controls"')
        end = src.find('elif self.path == "/api/ai_ask"', start)
        self.assertGreater(start, 0)
        self.assertGreater(end, start)
        block = src[start:end]
        for token in ("WALLET_PRIVATE_KEY", "private_key", "secret", "signer"):
            self.assertNotIn(token, block, token)
        self.assertIn("LIVE cannot be enabled from GUI/API", src)


if __name__ == "__main__":
    unittest.main()
