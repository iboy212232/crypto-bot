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
