"""Read-only comparison of liquidity filters on already executed PAPER entries."""

import argparse
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

FLOORS_USD = (5_000, 10_000, 20_000)
MIN_SAMPLE = 20


def load_trades(ledger, decisions, since_ts):
    """Match closed PAPER trades to their exact decision-time liquidity."""
    with closing(sqlite3.connect(Path(ledger).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("ATTACH DATABASE ? AS ml", (Path(decisions).resolve().as_uri() + "?mode=ro",))
        db.execute("PRAGMA query_only=ON")
        rows = db.execute("""
            SELECT t.entry_ts, t.exit_ts, t.mint, t.arm, t.reason, t.pnl_usd,
                   CASE WHEN json_valid(d.features_json)
                        THEN json_extract(d.features_json, '$.liquidity_usd') END AS liquidity_usd
              FROM trades AS t
              LEFT JOIN ml.decisions AS d ON d.decision_id = t.decision_id
                                         AND d.mint = t.mint AND t.link_confidence = 'exact'
             WHERE t.mode = 'PAPER' AND t.source = 'bot' AND t.entry_ts >= ?
               AND t.pnl_usd IS NOT NULL
             ORDER BY t.entry_ts, t.trade_id
        """, (since_ts,)).fetchall()
    return [dict(row) for row in rows]


def compare(trades, floor_usd):
    kept = [trade for trade in trades if floor_usd is None or trade["liquidity_usd"] >= floor_usd]
    baseline = sum(trade["pnl_usd"] for trade in trades)
    pnl = sum(trade["pnl_usd"] for trade in kept)
    return {
        "trades": len(kept), "mints": len({trade["mint"] for trade in kept}),
        "pnl_usd": round(pnl, 2), "delta_vs_all_usd": round(pnl - baseline, 2),
        "mean_pnl_per_trade_usd": round(pnl / len(kept), 2) if kept else None,
        "liq_collapse_exits": sum(trade["reason"] == "liq-collapse" for trade in kept),
    }


def evaluate(trades):
    """Select on early resolved trades, then score later entries for unseen mints."""
    eligible = sorted((trade for trade in trades
                       if isinstance(trade["liquidity_usd"], (int, float))
                       and trade["liquidity_usd"] > 0),
                      key=lambda trade: trade["entry_ts"])
    result = {"observed_trades": len(trades), "matched_liquidity": len(eligible),
              "candidate_floor_usd": None, "holdout": None}
    if not eligible:
        return result

    boundary = eligible[int(len(eligible) * 0.7)]["entry_ts"]
    earlier_mints = {trade["mint"] for trade in trades if trade["entry_ts"] < boundary}
    training = [trade for trade in eligible if trade["entry_ts"] < boundary and trade["exit_ts"] < boundary]
    holdout = [trade for trade in eligible if trade["entry_ts"] >= boundary
               and trade["mint"] not in earlier_mints]
    result.update(split_ts=boundary, selection_trades=len(training), holdout_trades=len(holdout))
    options = [(floor, compare(training, floor)) for floor in FLOORS_USD]
    viable = [(floor, stats) for floor, stats in options if stats["delta_vs_all_usd"] > 0
              and stats["mints"] >= MIN_SAMPLE and stats["trades"] * 2 >= len(training)]
    if not viable:
        return result

    floor, stats = max(viable, key=lambda option: option[1]["delta_vs_all_usd"])
    result.update(candidate_floor_usd=floor, selection=stats)
    if holdout:
        score = compare(holdout, floor)
        result["holdout"] = {
            "baseline": compare(holdout, None), "candidate": score,
            "sufficient_mints": score["mints"] >= MIN_SAMPLE,
            "by_arm": {
                arm: compare([trade for trade in holdout if trade["arm"] == arm], floor)
                for arm in sorted({trade["arm"] for trade in holdout})
            },
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True, help="PAPER trade ledger SQLite")
    parser.add_argument("--decisions", required=True, help="ML decisions SQLite")
    parser.add_argument("--since-ts", type=float, default=time.time() - 3 * 86400,
                        help="Earliest entry as a Unix timestamp, default 72 hours ago")
    args = parser.parse_args()
    print(json.dumps(evaluate(load_trades(args.ledger, args.decisions, args.since_ts)), indent=2))
