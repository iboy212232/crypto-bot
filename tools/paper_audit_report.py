"""Read-only PAPER audit. Match exact prices within a short entry window."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def report(ledger, decisions=None, seconds=5):
    with closing(sqlite3.connect(Path(ledger).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        result = dict(window_sec=seconds)
        pairs = db.execute("""
            SELECT a.arm,b.arm,a.pool=b.pool,b.trade_id,b.pnl_usd
              FROM trades a JOIN trades b ON a.mint=b.mint
               AND a.entry_price=b.entry_price AND a.exit_price=b.exit_price
               AND b.entry_ts BETWEEN a.entry_ts AND a.entry_ts+?
               AND (a.entry_ts,a.seq)<(b.entry_ts,b.seq)
             WHERE a.mode='PAPER' AND b.mode='PAPER'""", (seconds,)).fetchall()
        later = {r[3]: r[4] for r in pairs}
        result.update(pairs=len(pairs), same_arm=sum(a == b for a,b,*_ in pairs),
                      same_pool=sum(bool(r[2]) for r in pairs), later_trades=len(later),
                      later_pnl_usd=round(sum(x for x in later.values() if x is not None), 4))
        if decisions:
            db.execute("ATTACH DATABASE ? AS ml", (Path(decisions).resolve().as_uri() + "?mode=ro",))
            result["liquidity"] = [dict(source=source, trades=n, pnl_usd=round(pnl, 4))
                for source,n,pnl in db.execute("""
                    SELECT COALESCE(json_extract(a.exit_json,'$.liquidity_source'),
                        CASE WHEN json_extract(a.exit_json,'$.observed_liquidity_usd')>0 THEN 'exit'
                             WHEN a.exit_json IS NULL THEN 'unknown' ELSE 'legacy_missing' END) AS source,
                        COUNT(*),COALESCE(SUM(t.pnl_usd),0)
                    FROM trades t LEFT JOIN ml.decision_audits a ON t.decision_id=a.decision_id
                    WHERE t.mode='PAPER' GROUP BY 1 ORDER BY 1""")]
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--decisions")
    parser.add_argument("--seconds", type=int, default=5)
    args = parser.parse_args()
    if args.seconds < 0:
        parser.error("--seconds must be non-negative")
    print(json.dumps(report(args.ledger, args.decisions, args.seconds), indent=2))
