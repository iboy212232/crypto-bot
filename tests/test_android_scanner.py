import json
import os
from unittest.mock import Mock, patch

import android_api
import shadow_wallet as sw


def test_scan_feed_and_watch_lookup(tmp_path):
    with patch.dict(os.environ, {}, clear=True):
        directory = str(tmp_path)
        assert not json.loads(android_api.scanner(directory, "[]"))["events"]
        from ml.ml_base import scan_events as scan
        path = tmp_path / "ml_events.sqlite3"
        scan.record_scan_event(mint="a", stage="rejected", reason="low", price=1, ts=1, db_path=path)
        scan.record_scan_event(mint="a", stage="entered", price=2, ts=2, db_path=path)
        scan.record_scan_event(mint="b", stage="evaluated", ts=3, db_path=path)
        data = json.loads(android_api.scanner(directory, '["a","b","c"]', "a"))
        assert [e["stage"] for e in data["events"][:2]] == ["entered", "rejected"]
        assert {e["mint"] for e in data["events"]} == {"a", "b", "c"}
        assert data["prices"] == [[1,1],[2,2]]
        assert data["events"][1]["reason"] == "low"


def test_web_watchlist_prefers_latest_decision(tmp_path):
    from ml.ml_base import scan_events as scan
    path = tmp_path / "ml_events.sqlite3"
    for mint, stage, ts in (("a", "rejected", 1), ("a", "shortlisted", 2), ("a", "evaluated", 3),
                            ("b", "evaluated", 4), ("c", "entered", 5)):
        scan.record_scan_event(mint=mint, stage=stage, ts=ts, db_path=path)
    rows = scan.latest_scan_events(["a", "b", "missing"], db_path=path)
    assert [(r["mint"], r["stage"]) for r in rows] == [("a", "shortlisted"), ("b", "evaluated")]


def test_pause_blocks_paper_before_new_orders(tmp_path, monkeypatch):
    import dex_bot
    monkeypatch.setattr(dex_bot,"PHONE",True)
    state = tmp_path / "dex_state.json"
    monkeypatch.setenv("DEX_STATE_FILE",str(state))
    path = sw.database(state)
    sw.initialize(path, ["a"],mode="paper")
    sw.configure(path, {"mode":"paused"})
    engine = Mock()
    dex_bot.Engine._entries(engine, "pool", {})
    engine.watch.get.assert_not_called()
    sw.configure(path, {"mode":"paper","revision":1})
    engine.watch.get.return_value = {"quote_retry_at":20}
    engine.now.return_value = 10
    dex_bot.Engine._entries(engine, "pool", {})
    engine.watch.get.assert_called_once_with("pool")
