"""Read the phone's bounded scanner journal without running another scan."""
import sqlite3
from contextlib import closing
from pathlib import Path


def snapshot(directory, watched, selected=""):
    from ml.ml_base.scan_events import scanner_summary
    path = Path(directory) / "ml_events.sqlite3"
    if not path.is_file():
        return dict(events=[], summary={}, prices=[])
    summary = scanner_summary(db_path=path)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""SELECT id,ts,mint,pool,symbol,stage,reason,security,
            age_min,liq_usd,vol_5m,txns,price,arm FROM scan_events
            WHERE stage IN ('shortlisted','entered','rejected')
            ORDER BY ts DESC,id DESC LIMIT 500""")
        events = [dict(row) for row in rows]
        seen = {e["mint"] for e in events}
        for mint in set(watched[:100]) - seen:
            row = db.execute("SELECT * FROM scan_events WHERE mint=? ORDER BY ts DESC,id DESC LIMIT 1",
                             (mint,)).fetchone()
            events.append(dict(row) if row else dict(mint=mint, symbol=mint[:10], stage="unknown"))
        prices = []
        if selected:
            prices = [list(r) for r in db.execute("""SELECT DISTINCT ts,price FROM scan_events
                WHERE mint=? AND price>0 ORDER BY ts DESC LIMIT 2000""", (selected,))]
    return dict(events=events, summary=summary, prices=prices[::-1])
