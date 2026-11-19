"""Web UI regressions: wallet/on-chain panels and dashboard summary cards."""

import unittest
from unittest.mock import patch

from gui import app


class WebUiTests(unittest.TestCase):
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
        self.assertIn("s.wallet || {}", app.HTML)
        self.assertIn("s.onchain || {}", app.HTML)


if __name__ == "__main__":
    unittest.main()
