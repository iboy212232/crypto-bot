import time
from gui import app


def test_stats_day_report(monkeypatch):
    t = time.time()
    rows = [{"ts": t - i * 60, "pnl_usd": 10 if i % 2 else -4, "pnl_pct": 5 if i % 2 else -5,
             "arm": "a", "name": "X", "reason": "stop"} for i in range(4)]
    monkeypatch.setattr(app, "read_paper_rows", lambda: (rows, []))
    out = app._stats_payload()
    d = out["detail"]
    assert out["days"][-1]["trades"] == 4
    assert d["pnl"] == 12 and d["win_rate"] == 50.0 and d["profit_factor"] == 2.5
    assert d["max_drawdown"] == -4 and sum(d["hours"]) == 12


def test_live_stats_are_in_sol(monkeypatch):
    t = time.time()
    rows = [{"ts": t, "pnl_usd": None, "pnl_pct": 1.0, "pnl_sol": 0.0012, "arm": "a", "name": "X", "reason": "tp"},
            {"ts": t, "pnl_usd": None, "pnl_pct": -1.0, "pnl_sol": -0.0002, "arm": "a", "name": "X", "reason": "sl"}]
    monkeypatch.setattr(app, "read_live_rows", lambda: rows)
    out = app._stats_payload("live")
    assert out["unit"] == "SOL" and out["days"][-1]["pnl"] == 0.001
    assert out["detail"]["profit_factor"] == 6 and out["detail"]["win_rate"] == 50.0


def test_champion_gets_trades_oldest_first(monkeypatch):
    now = time.time()
    rows = [{"ts": now - i, "arm": "a", "pnl_usd": 1, "pnl_pct": 1, "_ordinal": i} for i in range(3)]
    seen = []
    monkeypatch.setattr(app, "read_paper_rows", lambda: (rows, []))
    monkeypatch.setattr(app, "champion_from", lambda r: seen.extend(x["ts"] for x in r))
    app.state_json()
    assert len(seen) == 3 and seen == sorted(seen)
