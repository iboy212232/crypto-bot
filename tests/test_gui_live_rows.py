"""The dashboard reads LIVE history from the ledger, not from dex_live_trades.csv."""
import sys
import unittest
from unittest.mock import patch

from ledger_helpers import LedgerTestCase, closed, live
from gui import app


class LiveRowsTests(LedgerTestCase):
    def test_live_trade_comes_from_ledger_with_sol_out(self):
        self.repo.open_position(live("L1"))
        self.repo.mark_closing("L1")
        self.repo.close_position(closed("L1", exit_price=None, pnl_usd=None, pnl_pct=None,
                                        pnl_sol=0.01,
                                        writeoff_evidence={"type": "balance_reconciliation"}))
        with patch("ml.ml_base.trade_repository.default_ledger_path",
                   return_value=self.path):
            rows = app.read_live_rows()
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertAlmostEqual(r["sol_in"], 0.05)
        self.assertAlmostEqual(r["sol_out"], 0.06)
        self.assertEqual(app.live_row(r)["arm"], "momentum_fast")

    def test_missing_ledger_is_empty(self):
        with patch("ml.ml_base.trade_repository.default_ledger_path",
                   return_value=self.dir / "nope.sqlite3"):
            self.assertEqual(app.read_live_rows(), [])


if __name__ == "__main__":
    unittest.main()
