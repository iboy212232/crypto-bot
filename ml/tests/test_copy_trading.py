"""Stage 11 Copy Trading tests — all offline with fixtures."""

import json
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock

from ml.ml_base.copy_trading import (
    COPY_VERSION,
    COPY_WATCHLIST_TABLE, COPY_SIGNALS_TABLE,
    LABEL_KOL, LABEL_SMART_MONEY, LABEL_WHALE,
    ACTION_BUY, ACTION_SELL, ACTION_TRANSFER,
    DEFAULT_COPY_ENABLED,
    CopySignal, CopyWatchlist, CopyTrader,
    detect_copy_signals, record_copy_signal, get_copy_signal,
    list_copy_signals, mark_copied, copy_summary,
    _ui_amount,
)

ADDRESS = "Es9vQFrZaZdMHwFcWcr7Pw3F1B3G9w5gL8wL4hP2jK"
ADDRESS_B = "7xKXtg2CW87d97yxRFSDWhBK9Wu86tVzqXqJ7v7LrF"


def make_intel(address=ADDRESS, holdings=None, balance_native=1.0,
               balance_usd=100.0, tx_count_24h=0, labels=None, pnl_24h_usd=None):
    h = holdings or []
    return {
        "address": address,
        "balance_native": balance_native,
        "balance_usd": balance_usd,
        "holding_count": len(h),
        "holdings": h,
        "tx_count_24h": tx_count_24h,
        "labels": labels or [],
        "confidence": "medium",
        "provider": "test",
    }


# ---------------------------------------------------------------------------
# CopySignal container
# ---------------------------------------------------------------------------

class CopySignalTests(unittest.TestCase):
    def test_defaults(self):
        s = CopySignal(ADDRESS, "mint-A", ACTION_BUY)
        self.assertEqual(s.address, ADDRESS)
        self.assertEqual(s.token, "mint-A")
        self.assertEqual(s.action, ACTION_BUY)
        self.assertIsNone(s.amount_usd)
        self.assertEqual(s.confidence, "low")
        self.assertFalse(s.copied)
        self.assertIsInstance(s.signal_id, str)
        self.assertEqual(len(s.signal_id), 36)

    def test_container_dict_and_attr(self):
        s = CopySignal(ADDRESS, "mint-A", ACTION_SELL, amount_usd=42.5,
                       confidence="high", label=LABEL_KOL)
        self.assertAlmostEqual(s["amount_usd"], 42.5)
        self.assertEqual(s.label, LABEL_KOL)
        self.assertEqual(s.confidence, "high")

    def test_to_dict_to_json(self):
        s = CopySignal(ADDRESS, "mint-A", ACTION_BUY, amount_usd=10.0)
        d = s.to_dict()
        self.assertEqual(d["address"], ADDRESS)
        j = s.to_json()
        self.assertIn(ADDRESS, j)
        self.assertIn("mint-A", j)

    def test_all_actions(self):
        for action in (ACTION_BUY, ACTION_SELL, ACTION_TRANSFER):
            s = CopySignal(ADDRESS, "mint", action)
            self.assertEqual(s.action, action)


# ---------------------------------------------------------------------------
# _ui_amount helper
# ---------------------------------------------------------------------------

class UiAmountTests(unittest.TestCase):
    def test_ui_amount(self):
        self.assertAlmostEqual(_ui_amount({"ui_amount": "1.5"}), 1.5)
        self.assertAlmostEqual(_ui_amount({"amount": "2"}), 2.0)
        self.assertIsNone(_ui_amount({}))
        self.assertIsNone(_ui_amount({"ui_amount": "not-a-number"}))


# ---------------------------------------------------------------------------
# detect_copy_signals
# ---------------------------------------------------------------------------

class DetectCopySignalsTests(unittest.TestCase):
    def test_new_holding_buy_signal(self):
        cur = make_intel(holdings=[{"mint": "mint-A", "ui_amount": "10.0"}])
        prev = make_intel(holdings=[])
        sigs = detect_copy_signals(cur, prev)
        self.assertEqual(len(sigs), 1)
        self.assertEqual(sigs[0].action, ACTION_BUY)
        self.assertEqual(sigs[0].token, "mint-A")
        self.assertIsNone(sigs[0].amount_usd)
        self.assertAlmostEqual(sigs[0].token_amount, 10.0)

    def test_disappeared_holding_sell_signal(self):
        cur = make_intel(holdings=[])
        prev = make_intel(holdings=[{"mint": "mint-B", "ui_amount": "5.0"}])
        sigs = detect_copy_signals(cur, prev)
        self.assertEqual(len(sigs), 1)
        self.assertEqual(sigs[0].action, ACTION_SELL)
        self.assertEqual(sigs[0].token, "mint-B")

    def test_no_change_no_signal(self):
        h = [{"mint": "mint-A", "ui_amount": "10.0"}]
        cur = make_intel(holdings=h, tx_count_24h=3)
        prev = make_intel(holdings=h, tx_count_24h=3)
        sigs = detect_copy_signals(cur, prev)
        self.assertEqual(len(sigs), 0)

    def test_tx_increase_transfer_signal(self):
        cur = make_intel(tx_count_24h=5)
        prev = make_intel(tx_count_24h=2)
        sigs = detect_copy_signals(cur, prev)
        transfer = [s for s in sigs if s.action == ACTION_TRANSFER]
        self.assertEqual(len(transfer), 1)
        self.assertEqual(transfer[0].tx_delta, 3)

    def test_empty_input(self):
        self.assertEqual(detect_copy_signals(None), [])
        self.assertEqual(detect_copy_signals({}), [])
        self.assertEqual(detect_copy_signals(make_intel()), [])

    def test_watchlist_filter_enabled_only(self):
        wl = CopyWatchlist(db_path=f"{tempfile.mkdtemp()}/c.sqlite")
        wl.add(ADDRESS, label=LABEL_KOL, enabled=True)
        wl.add(ADDRESS_B, label=LABEL_WHALE, enabled=False)
        cur = make_intel(address=ADDRESS, holdings=[{"mint": "mint-X", "ui_amount": "1.0"}])
        prev = make_intel(address=ADDRESS, holdings=[])
        sigs = detect_copy_signals(cur, prev, watchlist=wl)
        self.assertEqual(len(sigs), 1)
        # unwatched address -> no signal
        cur_b = make_intel(address=ADDRESS_B, holdings=[{"mint": "mint-Y", "ui_amount": "1.0"}])
        prev_b = make_intel(address=ADDRESS_B, holdings=[])
        sigs_b = detect_copy_signals(cur_b, prev_b, watchlist=wl)
        self.assertEqual(len(sigs_b), 0)

    def test_bad_watchlist_returns_empty_not_crash(self):
        class BadWatchlist:
            def addresses(self, enabled_only=True):
                raise RuntimeError("down")
        cur = make_intel(holdings=[{"mint": "mint-A", "ui_amount": "1.0"}])
        prev = make_intel(holdings=[])
        # should not raise even if watchlist breaks
        sigs = detect_copy_signals(cur, prev, watchlist=BadWatchlist())
        self.assertEqual(sigs, [])


# ---------------------------------------------------------------------------
# CopyWatchlist persistence
# ---------------------------------------------------------------------------

class CopyWatchlistTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = f"{self.tmp.name}/c.sqlite"

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_and_list(self):
        wl = CopyWatchlist(db_path=self.db)
        wid = wl.add(ADDRESS, label=LABEL_KOL, enabled=True, note="top trader")
        self.assertIsInstance(wid, str)
        rows = wl.get_entries()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["address"], ADDRESS)
        self.assertEqual(rows[0]["label"], LABEL_KOL)
        self.assertEqual(rows[0]["enabled"], 1)
        self.assertEqual(rows[0]["note"], "top trader")

    def test_add_idempotent(self):
        wl = CopyWatchlist(db_path=self.db)
        wl.add(ADDRESS, label=LABEL_KOL, enabled=True)
        wid2 = wl.add(ADDRESS, label=LABEL_WHALE, enabled=False)
        rows = wl.get_entries()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["label"], LABEL_WHALE)
        self.assertEqual(rows[0]["enabled"], 0)

    def test_remove(self):
        wl = CopyWatchlist(db_path=self.db)
        wl.add(ADDRESS)
        self.assertTrue(wl.remove(ADDRESS))
        self.assertFalse(wl.remove(ADDRESS))
        self.assertEqual(len(wl.get_entries()), 0)

    def test_set_enabled(self):
        wl = CopyWatchlist(db_path=self.db)
        wl.add(ADDRESS, enabled=False)
        self.assertTrue(wl.set_enabled(ADDRESS, True))
        self.assertEqual(wl.get_entries(enabled_only=True)[0]["address"], ADDRESS)
        self.assertFalse(wl.set_enabled("nonexistent", True))

    def test_addresses_enabled_only(self):
        wl = CopyWatchlist(db_path=self.db)
        wl.add(ADDRESS, enabled=True)
        wl.add(ADDRESS_B, enabled=False)
        self.assertEqual(wl.addresses(enabled_only=True), [ADDRESS])
        self.assertEqual(len(wl.addresses(enabled_only=False)), 2)


# ---------------------------------------------------------------------------
# record / get / list / mark_copied
# ---------------------------------------------------------------------------

class SignalPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = f"{self.tmp.name}/c.sqlite"

    def tearDown(self):
        self.tmp.cleanup()

    def test_record_and_get(self):
        sig = CopySignal(ADDRESS, "mint-A", ACTION_BUY, amount_usd=10.0,
                         confidence="medium", label=LABEL_KOL)
        sid = record_copy_signal(sig, db_path=self.db)
        self.assertEqual(sid, sig.signal_id)
        got = get_copy_signal(sid, db_path=self.db)
        self.assertIsNotNone(got)
        self.assertEqual(got["address"], ADDRESS)
        self.assertEqual(got["token"], "mint-A")
        self.assertEqual(got["action"], ACTION_BUY)
        self.assertAlmostEqual(got["amount_usd"], 10.0)
        self.assertEqual(got["confidence"], "medium")
        self.assertEqual(got["label"], LABEL_KOL)
        self.assertEqual(got["copied"], 0)

    def test_record_dict_input(self):
        sid = record_copy_signal(
            {"address": ADDRESS, "token": "mint-B", "action": ACTION_SELL},
            db_path=self.db,
        )
        got = get_copy_signal(sid, db_path=self.db)
        self.assertIsNotNone(got)
        self.assertEqual(got["action"], ACTION_SELL)

    def test_get_missing_returns_none(self):
        self.assertIsNone(get_copy_signal("nope", db_path=self.db))

    def test_list_signals_order_and_limit(self):
        record_copy_signal(CopySignal(ADDRESS, "a", ACTION_BUY), db_path=self.db)
        record_copy_signal(CopySignal(ADDRESS, "b", ACTION_SELL), db_path=self.db)
        rows = list_copy_signals(limit=1, db_path=self.db)
        self.assertEqual(len(rows), 1)

    def test_list_filter_by_address(self):
        record_copy_signal(CopySignal(ADDRESS, "a", ACTION_BUY), db_path=self.db)
        record_copy_signal(CopySignal(ADDRESS_B, "b", ACTION_SELL), db_path=self.db)
        rows = list_copy_signals(address=ADDRESS, db_path=self.db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["address"], ADDRESS)

    def test_list_filter_by_copied(self):
        sid1 = record_copy_signal(CopySignal(ADDRESS, "a", ACTION_BUY), db_path=self.db)
        sid2 = record_copy_signal(CopySignal(ADDRESS, "b", ACTION_SELL), db_path=self.db)
        mark_copied(sid1, result="paper_advisory", db_path=self.db)
        copied = list_copy_signals(copied=True, db_path=self.db)
        not_copied = list_copy_signals(copied=False, db_path=self.db)
        self.assertEqual(len(copied), 1)
        self.assertEqual(len(not_copied), 1)
        self.assertEqual(copied[0]["signal_id"], sid1)

    def test_mark_copied(self):
        sid = record_copy_signal(CopySignal(ADDRESS, "a", ACTION_BUY), db_path=self.db)
        self.assertTrue(mark_copied(sid, result="ok", db_path=self.db))
        got = get_copy_signal(sid, db_path=self.db)
        self.assertEqual(got["copied"], 1)
        self.assertEqual(got["copy_result"], "ok")
        self.assertFalse(mark_copied("nope", db_path=self.db))


# ---------------------------------------------------------------------------
# copy_summary
# ---------------------------------------------------------------------------

class CopySummaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = f"{self.tmp.name}/c.sqlite"

    def tearDown(self):
        self.tmp.cleanup()

    def test_summary(self):
        wl = CopyWatchlist(db_path=self.db)
        wl.add(ADDRESS, enabled=True)
        wl.add(ADDRESS_B, enabled=False)
        record_copy_signal(CopySignal(ADDRESS, "a", ACTION_BUY, confidence="high"), db_path=self.db)
        record_copy_signal(CopySignal(ADDRESS, "b", ACTION_SELL, confidence="low"), db_path=self.db)
        s = copy_summary(db_path=self.db)
        self.assertEqual(s["total_signals"], 2)
        self.assertEqual(s["watchlist_enabled"], 1)
        self.assertEqual(s["by_action"].get(ACTION_BUY), 1)
        self.assertEqual(s["by_action"].get(ACTION_SELL), 1)
        self.assertEqual(s["by_confidence"].get("high"), 1)
        self.assertEqual(s["by_confidence"].get("low"), 1)
        self.assertIsNotNone(s["latest"])


# ---------------------------------------------------------------------------
# CopyTrader OOP
# ---------------------------------------------------------------------------

class CopyTraderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = f"{self.tmp.name}/c.sqlite"

    def tearDown(self):
        self.tmp.cleanup()

    def test_check_wallet_detects_and_persists(self):
        trader = CopyTrader(db_path=self.db, auto_copy=False)
        trader.add_watch(ADDRESS, label=LABEL_KOL)
        cur = make_intel(holdings=[{"mint": "mint-NEW", "ui_amount": "3.0"}])
        prev = make_intel(holdings=[])
        sigs = trader.check_wallet(cur, prev)
        self.assertEqual(len(sigs), 1)
        self.assertEqual(sigs[0].action, ACTION_BUY)
        # persisted
        rows = trader.list_signals()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["token"], "mint-NEW")

    def test_auto_copy_marks_copied(self):
        trader = CopyTrader(db_path=self.db, auto_copy=True,
                            confidence_min="low")
        trader.add_watch(ADDRESS, label=LABEL_SMART_MONEY)
        cur = make_intel(holdings=[{"mint": "mint-X", "ui_amount": "1.0"}])
        prev = make_intel(holdings=[])
        sigs = trader.check_wallet(cur, prev)
        self.assertEqual(len(sigs), 1)
        rows = trader.list_signals(copied=True)
        self.assertEqual(len(rows), 1)

    def test_auto_copy_off_does_not_mark(self):
        trader = CopyTrader(db_path=self.db, auto_copy=False)
        trader.add_watch(ADDRESS)
        cur = make_intel(holdings=[{"mint": "mint-Y", "ui_amount": "1.0"}])
        prev = make_intel(holdings=[])
        trader.check_wallet(cur, prev)
        rows = trader.list_signals(copied=True)
        self.assertEqual(len(rows), 0)

    def test_confidence_min_filter(self):
        trader = CopyTrader(db_path=self.db, auto_copy=True,
                            confidence_min="medium")
        trader.add_watch(ADDRESS)
        # detect_copy_signals always produces "low" confidence signals,
        # so none should be auto-copied with medium min.
        cur = make_intel(holdings=[{"mint": "mint-Z", "ui_amount": "1.0"}])
        prev = make_intel(holdings=[])
        trader.check_wallet(cur, prev)
        rows = trader.list_signals(copied=True)
        self.assertEqual(len(rows), 0)

    def test_unwatched_address_ignored(self):
        trader = CopyTrader(db_path=self.db, auto_copy=True)
        # no watchlist entries -> empty addresses set -> signals filtered out
        cur = make_intel(holdings=[{"mint": "mint-W", "ui_amount": "1.0"}])
        prev = make_intel(holdings=[])
        sigs = trader.check_wallet(cur, prev)
        self.assertEqual(len(sigs), 0)

    def test_add_remove_list_watch(self):
        trader = CopyTrader(db_path=self.db)
        trader.add_watch(ADDRESS, label=LABEL_KOL, note="n")
        self.assertEqual(len(trader.list_watch()), 1)
        self.assertTrue(trader.remove_watch(ADDRESS))
        self.assertEqual(len(trader.list_watch()), 0)

    def test_summary(self):
        trader = CopyTrader(db_path=self.db)
        trader.add_watch(ADDRESS, enabled=True)
        record_copy_signal(CopySignal(ADDRESS, "a", ACTION_BUY), db_path=self.db)
        s = trader.summary()
        self.assertEqual(s["total_signals"], 1)
        self.assertEqual(s["watchlist_enabled"], 1)

    def test_defaults(self):
        trader = CopyTrader()
        self.assertFalse(trader.auto_copy)
        self.assertEqual(trader.confidence_min, "low")


if __name__ == "__main__":
    unittest.main()
