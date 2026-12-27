import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dex_bot
from gui import app
from paper_trades import PAPER_TRADE_FIELDS, load_paper_trades
from tests.ledger_helpers import use_temp_ledger


def row(ts, name="tok", arm="a", mint="mint1", pnl_usd="1", pnl_pct="2", reason="target", **extra):
    data = dict(ts=str(ts), arm=arm, name=name, mint=mint, pnl_usd=pnl_usd, pnl_pct=pnl_pct,
                reason=reason)
    data.update(extra)
    return data


class TradeChartTests(unittest.TestCase):
    """The chart reads trades from the ledger; data comes in through the import, as on the server."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.csv = Path(tmp.name) / "seed.csv"
        use_temp_ledger(self)

    def seed(self, rows):
        """Imports rows into the ledger and returns their trade_id in order of exit time."""
        with open(self.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(PAPER_TRADE_FIELDS))
            w.writeheader()
            for r in rows:
                w.writerow({name: r.get(name, "") for name in PAPER_TRADE_FIELDS})
        loaded = load_paper_trades(self.csv)
        dex_bot.open_trade_ledger().import_legacy_paper(loaded.rows, loaded.ordinals, str(self.csv), "sha")
        return [t["trade_id"] for t in dex_bot.open_trade_ledger().history_rows("PAPER")]

    def chart(self, trade_id, candles=None, error="no candles"):
        result = {"candles": candles or [], "stale": False, "error": error}
        with patch.object(app, "fetch_ohlcv", return_value=result):
            return app._trade_chart_payload(trade_id=trade_id, mode="paper")

    def test_trade_chart_payload_loads_chart(self):
        (tid,) = self.seed([row(1000, pool="pool1", entry_ts="900", entry_price="1.0",
                                exit_price="1.1", qty="10", usd="10")])
        payload = self.chart(tid, candles=[[900, 1, 1.2, 0.9, 1.1, 5]], error=None)
        self.assertTrue(payload["available"])
        self.assertEqual(payload["trade_id"], tid)
        self.assertEqual(payload["trade"]["mint"], "mint1")
        self.assertEqual(payload["entry_marker"]["ts"], 900.0)
        self.assertEqual(payload["exit_marker"]["ts"], 1000.0)
        self.assertEqual(len(payload["chart"]["candles"]), 1)

    def test_trade_chart_payload_no_ohlcv(self):
        (tid,) = self.seed([row(1000)])
        payload = self.chart(tid)
        self.assertTrue(payload["available"])
        self.assertTrue(payload["chart"]["error"])

    def test_trade_chart_payload_missing_optional_fields(self):
        (tid,) = self.seed([row(1000)])
        payload = self.chart(tid)
        self.assertTrue(payload["available"])
        self.assertIsNone(payload["trade"]["entry_time"])        # no data = None
        self.assertIsNone(payload["trade"]["entry_price"])

    def test_trade_chart_payload_multiple_trades(self):
        t1, t2 = self.seed([row(1000, name="tok1", mint="m1"), row(2000, name="tok2", mint="m2", reason="stop")])
        self.assertEqual(self.chart(t2)["trade"]["name"], "tok2")
        self.assertEqual(self.chart(t1)["trade"]["name"], "tok1")

    def test_trade_chart_payload_invalid_id(self):
        self.seed([row(1000)])
        self.assertFalse(self.chart("nope")["available"])

    def test_trade_chart_id_is_the_ledger_id(self):
        (tid,) = self.seed([row(1000)])
        self.assertEqual(self.chart(tid)["trade_id"], tid)
        self.assertTrue(tid)

    def test_fetch_ohlcv_before_timestamp_url(self):
        captured = {}
        def fake_get(path):
            captured["path"] = path
            return 200, {"data": {"attributes": {"ohlcv_list": [[1, 1.0, 1.0, 1.0, 1.0, 1.0]]}}}, None
        with patch.object(app, "_geckoterminal_get", side_effect=fake_get):
            res = app.fetch_ohlcv(pool="A5TiE5sZA8ZvYxEpxr9EEUTLUijxLKoPdiEcVt11iFVG", before_timestamp=12345, limit=10, timeframe="minute")
        self.assertIn("before_timestamp=12345", captured["path"])
        self.assertEqual(len(res["candles"]), 1)

    def test_fetch_ohlcv_intervals(self):
        captured = {}
        def fake_get(path):
            captured["path"] = path
            return 200, {"data": {"attributes": {"ohlcv_list": [[1, 1.0, 1.0, 1.0, 1.0, 1.0]]}}}, None
        for tf, expected in [("hour", "/ohlcv/hour"), ("day", "/ohlcv/day"), ("minute", "/ohlcv/minute")]:
            with patch.object(app, "_geckoterminal_get", side_effect=fake_get):
                app.fetch_ohlcv(pool="A5TiE5sZA8ZvYxEpxr9EEUTLUijxLKoPdiEcVt11iFVG", timeframe=tf, limit=5)
            self.assertIn(expected, captured["path"])

    def test_open_position_chart_still_works(self):
        # _position_detail_payload requires state; just ensure fetch_ohlcv default works
        with patch.object(app, "_geckoterminal_get", return_value=(200, {"data": {"attributes": {"ohlcv_list": [[1, 1.0, 1.0, 1.0, 1.0, 1.0]]}}}, None)):
            res = app.fetch_ohlcv(pool="A5TiE5sZA8ZvYxEpxr9EEUTLUijxLKoPdiEcVt11iFVG")
        self.assertEqual(res["error"], None)
        self.assertEqual(len(res["candles"]), 1)


if __name__ == "__main__":
    unittest.main()
