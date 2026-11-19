"""Stage 12 KOL Tracking tests — all offline with fixtures."""

import json
import tempfile
import time
import unittest
from pathlib import Path

from ml.ml_base.kol import (
    KOL_VERSION, KOL_TABLE, KOL_LABELS,
    CONSENSUS_NONE, CONSENSUS_LOW, CONSENSUS_MEDIUM, CONSENSUS_HIGH,
    DEFAULT_CONSENSUS_WINDOW_SEC,
    KOLSignal, KOLTracker,
    detect_kol_signals, kol_consensus,
    record_kol_signal, get_kol_signal, list_kol_signals, kol_summary,
    kol_for_decision,
)
from ml.ml_base.copy_trading import (
    LABEL_KOL, LABEL_SMART_MONEY, LABEL_WHALE,
    ACTION_BUY, ACTION_SELL, ACTION_TRANSFER,
    CopyWatchlist,
)

ADDRESS = "Es9vQFrZaZdMHwFcWcr7Pw3F1B3G9w5gL8wL4hP2jK"
ADDRESS_B = "7xKXtg2CW87d97yxRFSDWhBK9Wu86tVzqXqJ7v7LrF"
ADDRESS_C = "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R"


def make_intel(address=ADDRESS, holdings=None, tx_count_24h=0,
               labels=None):
    h = holdings or []
    labels = [LABEL_KOL] if labels is None else labels
    return {
        "address": address,
        "balance_native": 1.0,
        "balance_usd": 100.0,
        "holding_count": len(h),
        "holdings": h,
        "tx_count_24h": tx_count_24h,
        "labels": labels or [],
        "confidence": "medium",
        "provider": "test",
    }


def make_signal(wallet=ADDRESS, mint="mint-A", action=ACTION_BUY,
                label=LABEL_KOL, amount_usd=10.0, ts=None, confidence="low"):
    return KOLSignal(wallet, mint, action, label=label,
                     amount_usd=amount_usd, confidence=confidence,
                     ts=ts if ts is not None else time.time())


class TempDB:
    def __init__(self):
        self.dir = tempfile.mkdtemp()
        self.path = Path(self.dir) / "kol.sqlite3"


# ---------------------------------------------------------------------------
# KOLSignal container
# ---------------------------------------------------------------------------

class KOLSignalTests(unittest.TestCase):
    def test_defaults(self):
        s = KOLSignal(ADDRESS, "mint-A", ACTION_BUY)
        self.assertEqual(s.wallet, ADDRESS)
        self.assertEqual(s.mint, "mint-A")
        self.assertEqual(s.action, ACTION_BUY)
        self.assertEqual(s.label, LABEL_KOL)
        self.assertEqual(s.confidence, "low")
        self.assertIsInstance(s.signal_id, str)
        self.assertEqual(len(s.signal_id), 36)

    def test_attrs_and_dict(self):
        s = KOLSignal(ADDRESS, "mint-A", ACTION_SELL, label=LABEL_SMART_MONEY,
                      amount_usd=42.5, confidence="high")
        self.assertEqual(s["label"], LABEL_SMART_MONEY)
        self.assertAlmostEqual(s["amount_usd"], 42.5)
        self.assertIn("signal_id", s.to_dict())
        self.assertIn("wallet", json.loads(s.to_json()))

    def test_repr(self):
        self.assertIn("KOLSignal", repr(KOLSignal(ADDRESS, "mint-A", ACTION_BUY)))

    def test_missing_attr_raises(self):
        s = KOLSignal(ADDRESS, "mint-A", ACTION_BUY)
        with self.assertRaises(AttributeError):
            _ = s.nope


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

class DetectKOLSignalsTests(unittest.TestCase):
    def test_new_holding_is_buy(self):
        prev = make_intel(holdings=[])
        cur = make_intel(holdings=[{"mint": "mint-A", "ui_amount": 100}])
        signals = detect_kol_signals(cur, prev)
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0].action, ACTION_BUY)
        self.assertEqual(signals[0].mint, "mint-A")

    def test_disappeared_holding_is_sell(self):
        prev = make_intel(holdings=[{"mint": "mint-A", "ui_amount": 100}])
        cur = make_intel(holdings=[])
        signals = detect_kol_signals(cur, prev)
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0].action, ACTION_SELL)

    def test_tx_increase_is_transfer(self):
        prev = make_intel(tx_count_24h=1)
        cur = make_intel(tx_count_24h=3)
        signals = detect_kol_signals(cur, prev)
        self.assertTrue(any(s.action == ACTION_TRANSFER for s in signals))

    def test_non_kol_label_ignored_without_watchlist(self):
        prev = make_intel(holdings=[], labels=[LABEL_WHALE])
        cur = make_intel(holdings=[{"mint": "mint-A"}], labels=[LABEL_WHALE])
        self.assertEqual(detect_kol_signals(cur, prev), [])

    def test_watchlist_label_applied(self):
        db = TempDB()
        wl = CopyWatchlist(db_path=db.path)
        wl.add(ADDRESS, label=LABEL_KOL)
        prev = make_intel(holdings=[])
        cur = make_intel(holdings=[{"mint": "mint-A"}])
        signals = detect_kol_signals(cur, prev, watchlist=wl)
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0].label, LABEL_KOL)

    def test_watchlist_excludes_unwatched(self):
        db = TempDB()
        wl = CopyWatchlist(db_path=db.path)
        wl.add(ADDRESS_B, label=LABEL_KOL)
        prev = make_intel(holdings=[])
        cur = make_intel(holdings=[{"mint": "mint-A"}])
        self.assertEqual(detect_kol_signals(cur, prev, watchlist=wl), [])

    def test_smart_money_accepted(self):
        prev = make_intel(holdings=[], labels=[LABEL_SMART_MONEY])
        cur = make_intel(holdings=[{"mint": "mint-A"}],
                         labels=[LABEL_SMART_MONEY])
        self.assertEqual(len(detect_kol_signals(cur, prev)), 1)

    def test_bad_input_fail_closed(self):
        self.assertEqual(detect_kol_signals(None, None), [])
        self.assertEqual(detect_kol_signals("nope", 123), [])


# ---------------------------------------------------------------------------
# Consensus
# ---------------------------------------------------------------------------

class ConsensusTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(kol_consensus([]), {})

    def test_single_buy_low(self):
        out = kol_consensus([make_signal()])
        self.assertEqual(out["mint-A"]["consensus"], CONSENSUS_LOW)
        self.assertEqual(out["mint-A"]["direction"], "buy")
        self.assertEqual(out["mint-A"]["distinct_wallets"], 1)

    def test_two_wallets_medium(self):
        out = kol_consensus([make_signal(ADDRESS), make_signal(ADDRESS_B)])
        self.assertEqual(out["mint-A"]["consensus"], CONSENSUS_MEDIUM)
        self.assertEqual(out["mint-A"]["buy_wallets"], 2)

    def test_three_wallets_high(self):
        out = kol_consensus([make_signal(ADDRESS), make_signal(ADDRESS_B),
                             make_signal(ADDRESS_C)])
        self.assertEqual(out["mint-A"]["consensus"], CONSENSUS_HIGH)
        self.assertEqual(out["mint-A"]["strength"], 1.0)

    def test_buy_and_sell_net(self):
        out = kol_consensus([make_signal(ADDRESS, action=ACTION_BUY),
                             make_signal(ADDRESS_B, action=ACTION_SELL)])
        entry = out["mint-A"]
        self.assertEqual(entry["net_wallets"], 0)
        self.assertEqual(entry["direction"], "flat")
        self.assertEqual(entry["consensus"], CONSENSUS_NONE)

    def test_sell_consensus(self):
        out = kol_consensus([make_signal(ADDRESS, action=ACTION_SELL),
                             make_signal(ADDRESS_B, action=ACTION_SELL),
                             make_signal(ADDRESS_C, action=ACTION_SELL)])
        self.assertEqual(out["mint-A"]["direction"], "sell")
        self.assertEqual(out["mint-A"]["consensus"], CONSENSUS_HIGH)

    def test_transfer_ignored(self):
        self.assertEqual(kol_consensus([make_signal(action=ACTION_TRANSFER)]), {})

    def test_window_filters_old(self):
        old = make_signal(ts=time.time() - 7200)
        self.assertEqual(kol_consensus([old], window_sec=3600), {})
        self.assertIn("mint-A", kol_consensus([old], window_sec=10800))

    def test_amounts_summed(self):
        out = kol_consensus([make_signal(amount_usd=10.0),
                             make_signal(ADDRESS_B, amount_usd=5.5)])
        self.assertAlmostEqual(out["mint-A"]["buy_amount_usd"], 15.5)

    def test_bad_rows_skipped(self):
        out = kol_consensus([{"mint": None, "action": ACTION_BUY},
                             {"mint": "mint-A", "action": "weird"},
                             "junk"])
        self.assertEqual(out, {})

    def test_multiple_mints(self):
        out = kol_consensus([make_signal(mint="mint-A"),
                             make_signal(mint="mint-B")])
        self.assertEqual(set(out), {"mint-A", "mint-B"})


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

class PersistenceTests(unittest.TestCase):
    def test_record_and_get(self):
        db = TempDB()
        s = make_signal()
        sid = record_kol_signal(s, db_path=db.path)
        row = get_kol_signal(sid, db_path=db.path)
        self.assertEqual(row["wallet"], ADDRESS)
        self.assertEqual(row["mint"], "mint-A")
        self.assertEqual(row["action"], ACTION_BUY)

    def test_record_dict(self):
        db = TempDB()
        sid = record_kol_signal({"wallet": ADDRESS, "mint": "mint-A",
                                 "action": ACTION_SELL}, db_path=db.path)
        self.assertEqual(get_kol_signal(sid, db_path=db.path)["action"],
                         ACTION_SELL)

    def test_missing_wallet_raises(self):
        with self.assertRaises(ValueError):
            record_kol_signal({"mint": "mint-A"}, db_path=TempDB().path)

    def test_bad_type_raises(self):
        with self.assertRaises(ValueError):
            record_kol_signal(42, db_path=TempDB().path)

    def test_list_filters_mint(self):
        db = TempDB()
        record_kol_signal(make_signal(mint="mint-A"), db_path=db.path)
        record_kol_signal(make_signal(mint="mint-B"), db_path=db.path)
        self.assertEqual(len(list_kol_signals(db_path=db.path, mint="mint-A")), 1)
        self.assertEqual(len(list_kol_signals(db_path=db.path)), 2)

    def test_summary(self):
        db = TempDB()
        record_kol_signal(make_signal(), db_path=db.path)
        record_kol_signal(make_signal(ADDRESS_B, action=ACTION_SELL),
                          db_path=db.path)
        summary = kol_summary(db_path=db.path)
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["by_action"][ACTION_BUY], 1)
        self.assertEqual(summary["by_label"][LABEL_KOL], 2)
        self.assertEqual(summary["top_mints"][0]["mint"], "mint-A")

    def test_additive_does_not_delete(self):
        db = TempDB()
        record_kol_signal(make_signal(), db_path=db.path)
        record_kol_signal(make_signal(ADDRESS_B), db_path=db.path)
        self.assertEqual(len(list_kol_signals(db_path=db.path)), 2)


# ---------------------------------------------------------------------------
# OOP wrapper
# ---------------------------------------------------------------------------

class KOLTrackerTests(unittest.TestCase):
    def test_watch_and_list(self):
        db = TempDB()
        tracker = KOLTracker(db_path=db.path)
        tracker.watch(ADDRESS, label=LABEL_KOL)
        rows = tracker.list_watched()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["address"], ADDRESS)

    def test_unwatch(self):
        db = TempDB()
        tracker = KOLTracker(db_path=db.path)
        tracker.watch(ADDRESS, label=LABEL_KOL)
        self.assertTrue(tracker.unwatch(ADDRESS))
        self.assertEqual(tracker.list_watched(), [])

    def test_check_wallet_persists(self):
        db = TempDB()
        tracker = KOLTracker(db_path=db.path)
        tracker.watch(ADDRESS, label=LABEL_KOL)
        prev = make_intel(holdings=[])
        cur = make_intel(holdings=[{"mint": "mint-A"}])
        signals = tracker.check_wallet(cur, prev)
        self.assertEqual(len(signals), 1)
        self.assertEqual(len(list_kol_signals(db_path=db.path)), 1)

    def test_check_wallet_no_persist(self):
        db = TempDB()
        tracker = KOLTracker(db_path=db.path)
        tracker.watch(ADDRESS, label=LABEL_KOL)
        prev = make_intel(holdings=[])
        cur = make_intel(holdings=[{"mint": "mint-A"}])
        tracker.check_wallet(cur, prev, persist=False)
        self.assertEqual(list_kol_signals(db_path=db.path), [])

    def test_consensus_from_db(self):
        db = TempDB()
        tracker = KOLTracker(db_path=db.path)
        record_kol_signal(make_signal(ADDRESS), db_path=db.path)
        record_kol_signal(make_signal(ADDRESS_B), db_path=db.path)
        out = tracker.consensus()
        self.assertEqual(out["mint-A"]["consensus"], CONSENSUS_MEDIUM)

    def test_top_tokens(self):
        db = TempDB()
        tracker = KOLTracker(db_path=db.path)
        for wallet in (ADDRESS, ADDRESS_B, ADDRESS_C):
            record_kol_signal(make_signal(wallet), db_path=db.path)
        record_kol_signal(make_signal(ADDRESS, mint="mint-B"), db_path=db.path)
        top = tracker.top_tokens()
        self.assertEqual(top[0]["mint"], "mint-A")
        self.assertEqual(top[0]["consensus"], CONSENSUS_HIGH)

    def test_summary(self):
        db = TempDB()
        tracker = KOLTracker(db_path=db.path)
        record_kol_signal(make_signal(), db_path=db.path)
        self.assertEqual(tracker.summary()["total"], 1)


# ---------------------------------------------------------------------------
# Decision helper
# ---------------------------------------------------------------------------

class DecisionHelperTests(unittest.TestCase):
    def test_empty_is_advisory_flat(self):
        db = TempDB()
        out = kol_for_decision("mint-X", db_path=db.path)
        self.assertEqual(out["consensus"], CONSENSUS_NONE)
        self.assertEqual(out["direction"], "flat")
        self.assertTrue(out["advisory"])
        self.assertFalse(out["can_place_trade"])

    def test_reads_stored_signals(self):
        db = TempDB()
        record_kol_signal(make_signal(mint="mint-X"), db_path=db.path)
        out = kol_for_decision("mint-X", db_path=db.path)
        self.assertEqual(out["direction"], "buy")
        self.assertEqual(out["buy_wallets"], 1)


if __name__ == "__main__":
    unittest.main()
