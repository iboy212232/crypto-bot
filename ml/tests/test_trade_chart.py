import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gui import app
from paper_trades import PAPER_TRADE_FIELDS


class TradeChartTests(unittest.TestCase):
    def _make_csv(self, rows):
        """Fixtures always use the fixed paper contract, never rows[0].keys()."""
        d = Path(tempfile.mkdtemp())
        f = d / "trades.csv"
        import csv
        if rows:
            with open(f, "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(PAPER_TRADE_FIELDS))
                w.writeheader()
                for r in rows:
                    w.writerow({name: r.get(name, "") for name in PAPER_TRADE_FIELDS})
        return f

    def test_trade_chart_payload_loads_chart(self):
        rows = [{
            "ts": "1000", "arm": "a", "name": "tok", "mint": "mint1",
            "pnl_usd": "1", "pnl_pct": "2", "reason": "target", "hold_min": "5",
            "entry_ts": "900", "entry_price": "1.0", "exit_price": "1.1",
            "qty": "10", "usd": "10", "pool": "pool1",
        }]
        f = self._make_csv(rows)
        with patch.object(app, "TRADES_FILE", str(f)), \
             patch.object(app, "fetch_ohlcv", return_value={"candles": [[900, 1, 1.2, 0.9, 1.1, 5]], "stale": False, "error": None}):
            payload = app._trade_chart_payload(trade_id=1, mode="paper")
        self.assertTrue(payload["available"])
        self.assertEqual(payload["trade_id"], 1)
        self.assertEqual(payload["trade"]["mint"], "mint1")
        self.assertEqual(payload["entry_marker"]["ts"], 900.0)
        self.assertEqual(payload["exit_marker"]["ts"], 1000.0)
        self.assertEqual(len(payload["chart"]["candles"]), 1)

    def test_trade_chart_payload_no_ohlcv(self):
        rows = [{
            "ts": "1000", "arm": "a", "name": "tok", "mint": "mint1",
            "pnl_usd": "1", "pnl_pct": "2", "reason": "target", "hold_min": "5",
        }]
        f = self._make_csv(rows)
        with patch.object(app, "TRADES_FILE", str(f)), \
             patch.object(app, "fetch_ohlcv", return_value={"candles": [], "stale": False, "error": "no candles"}):
            payload = app._trade_chart_payload(trade_id=1, mode="paper")
        self.assertTrue(payload["available"])
        self.assertTrue(payload["chart"]["error"])

    def test_trade_chart_payload_missing_optional_fields(self):
        rows = [{"ts": "1000", "arm": "a", "name": "tok", "mint": "mint1",
                 "pnl_usd": "1", "pnl_pct": "2", "reason": "target"}]
        f = self._make_csv(rows)
        with patch.object(app, "TRADES_FILE", str(f)), \
             patch.object(app, "fetch_ohlcv", return_value={"candles": [], "stale": False, "error": "no candles"}):
            payload = app._trade_chart_payload(trade_id=1, mode="paper")
        self.assertTrue(payload["available"])
        # entry_ts estimated from hold_min (none) -> None
        self.assertIsNone(payload["trade"]["entry_time"])
        self.assertIsNone(payload["trade"]["entry_price"])

    def test_trade_chart_payload_durable_id(self):
        tid = "abc-123"
        rows = [{"trade_id": tid, "ts": "1000", "arm": "a", "name": "tok", "mint": "mint1",
                 "pnl_usd": "1", "pnl_pct": "2", "reason": "target"}]
        f = self._make_csv(rows)
        with patch.object(app, "TRADES_FILE", str(f)), \
             patch.object(app, "fetch_ohlcv", return_value={"candles": [], "stale": False, "error": "no candles"}):
            payload = app._trade_chart_payload(trade_id=tid, mode="paper")
        self.assertTrue(payload["available"])
        self.assertEqual(payload["trade_id"], tid)

    def test_trade_chart_payload_multiple_trades(self):
        rows = [
            {"trade_id": "id1", "ts": "1000", "arm": "a", "name": "tok1", "mint": "m1", "pnl_usd": "1", "pnl_pct": "2", "reason": "target"},
            {"trade_id": "id2", "ts": "2000", "arm": "b", "name": "tok2", "mint": "m2", "pnl_usd": "2", "pnl_pct": "3", "reason": "stop"},
        ]
        f = self._make_csv(rows)
        with patch.object(app, "TRADES_FILE", str(f)), \
             patch.object(app, "fetch_ohlcv", return_value={"candles": [], "stale": False, "error": "no candles"}):
            p1 = app._trade_chart_payload(trade_id="id2", mode="paper")
            p2 = app._trade_chart_payload(trade_id="id1", mode="paper")
        self.assertEqual(p1["trade"]["name"], "tok2")
        self.assertEqual(p2["trade"]["name"], "tok1")

    def test_trade_chart_payload_invalid_id(self):
        rows = [{"trade_id": "id1", "ts": "1000", "arm": "a", "name": "tok", "mint": "m1",
                 "pnl_usd": "1", "pnl_pct": "2", "reason": "target"}]
        f = self._make_csv(rows)
        with patch.object(app, "TRADES_FILE", str(f)), \
             patch.object(app, "fetch_ohlcv", return_value={"candles": [], "stale": False, "error": "no candles"}):
            payload = app._trade_chart_payload(trade_id="nope", mode="paper")
        self.assertFalse(payload["available"])

    def test_trade_chart_payload_old_csv_compat(self):
        rows = [{"ts": "1000", "arm": "a", "name": "tok", "mint": "m1",
                 "pnl_usd": "1", "pnl_pct": "2", "reason": "target"}]
        f = self._make_csv(rows)
        with patch.object(app, "TRADES_FILE", str(f)), \
             patch.object(app, "fetch_ohlcv", return_value={"candles": [], "stale": False, "error": "no candles"}):
            payload = app._trade_chart_payload(trade_id=1, mode="paper")
        self.assertTrue(payload["available"])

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
