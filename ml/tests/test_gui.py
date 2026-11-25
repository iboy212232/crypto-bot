"""Web UI regressions: wallet/on-chain panels and dashboard summary cards."""

import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from gui import app
from ml.ml_base.copy_trading import CopyWatchlist, LABEL_KOL


class WebUiTests(unittest.TestCase):
    def test_import_and_remove_wallets(self):
        db_path = Path(tempfile.mkdtemp()) / "watchlist.sqlite3"
        with patch.object(app, "CopyWatchlist",
                          side_effect=lambda: CopyWatchlist(db_path=db_path)):
            ok, _, extra = app._manage_watchlist({
                "action": "import",
                "label": LABEL_KOL,
                "addresses": (
                    "Es9vQFrZaZdMHwFcWcr7Pw3F1B3G9w5gL8wL4hP2jK\n"
                    "7xKXtg2CW87d97yxRFSDWhBK9Wu86tVzqXqJ7v7LrF"
                ),
            })
            self.assertTrue(ok)
            self.assertEqual(extra["imported"], 2)
            rows = CopyWatchlist(db_path=db_path).get_entries()
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(row["label"] == LABEL_KOL for row in rows))

            ok, _, _ = app._manage_watchlist({
                "action": "remove", "address": rows[0]["address"],
            })
            self.assertTrue(ok)
            self.assertEqual(len(CopyWatchlist(db_path=db_path).get_entries()), 1)

    def test_import_rejects_bad_addresses_without_partial_write(self):
        db_path = Path(tempfile.mkdtemp()) / "watchlist.sqlite3"
        with patch.object(app, "CopyWatchlist",
                          side_effect=lambda: CopyWatchlist(db_path=db_path)):
            ok, msg, _ = app._manage_watchlist({
                "action": "import",
                "addresses": "Es9vQFrZaZdMHwFcWcr7Pw3F1B3G9w5gL8wL4hP2jK\nbad",
            })
        self.assertFalse(ok)
        self.assertIn("nieprawidłowy", msg)
        self.assertEqual(CopyWatchlist(db_path=db_path).get_entries(), [])

    def test_wallet_payload_decodes_saved_holdings(self):
        with patch.object(app, "WALLET_ADDRESS", "wallet-1"), \
                patch.object(app, "wallet_summary", return_value={"total": 4}), \
                patch.object(app, "latest_wallet_snapshot", return_value={
                    "balance_native": 1.25,
                    "holdings_json": '[{"mint":"token-1","ui_amount":2}]',
                }):
            payload = app._wallet_payload()

        self.assertTrue(payload["available"])
        self.assertEqual(payload["total"], 4)
        self.assertEqual(payload["holdings"], [
            {"mint": "token-1", "ui_amount": 2},
        ])

    def test_invalid_holdings_json_fails_closed(self):
        self.assertEqual(app._json_list("{bad json"), [])
        self.assertEqual(app._json_list('{"not":"a list"}'), [])

    def test_wallet_and_onchain_cards_are_rendered(self):
        self.assertIn("$('c_wallet').textContent", app.HTML)
        self.assertIn("$('c_onchain').textContent", app.HTML)
        self.assertIn("watch_addresses", app.HTML)
        self.assertIn("Importuj do obserwowanych", app.HTML)
        self.assertIn("manageWatchlist", app.HTML)
        self.assertIn("s.wallet || {}", app.HTML)
        self.assertIn("s.onchain || {}", app.HTML)


if __name__ == "__main__":
    unittest.main()
