"""Find repeated near-simultaneous first entries. Timing does not imply ownership."""

import csv
import json
import sqlite3
from collections import defaultdict
from itertools import combinations
from pathlib import Path
from statistics import median

from ml.wallet_history import write_csv


def pairs(entries, split):
    by_token = defaultdict(list)
    for row in entries:
        by_token[row["mint"]].append((row["wallet"], int(row["ts"])))
    events = defaultdict(list)
    for group in by_token.values():
        for (a, t), (b, u) in combinations(sorted(group), 2):
            events[a, b].append((min(t, u), u - t))
    results = []
    for (a, b), both in events.items():
        past = [(t, d) for t, d in both if t + 60 < split and abs(d) <= 60]
        future = [(t, d) for t, d in both if t >= split and abs(d) <= 60]
        if len(past) < 10 or len({t // 86400 for t, d in past}) < 3:
            continue
        sign = 1 if sum(d > 0 for _, d in past) >= sum(d < 0 for _, d in past) else -1
        if sign < 0:
            a, b = b, a
        row = {"a": a, "b": b, "common_tokens": len(both)}
        for label, data in [("early", past), ("later", future)]:
            leads = [d * sign for _, d in data if d * sign > 0]
            row[label + "_a_first"] = len(leads)
            row[label + "_b_first"] = sum(d * sign < 0 for _, d in data)
            row[label + "_same_second"] = sum(d == 0 for _, d in data)
            row[label + "_median_delay_s"] = median(leads) if leads else None
            row[label + "_days"] = len({t // 86400 for t, _ in data})
        results.append(row)
    return sorted(
        results, key=lambda x: -max(x["early_a_first"], x["early_same_second"])
    )


def price_gaps(rows, entries, db, positions):
    # Skip ties, different quotes and trades not used in the original sample.
    valid = {(r["wallet"], r["mint"], int(r["ts"])) for r in entries}
    closed = {
        (r["wallet"], r["mint"], int(r["start"])): r
        for r in positions
        if r["status"] == "matched" and r["quote"] == "SOL"
    }
    prices = defaultdict(dict)
    for w, mint, ts, q, p, slot in db.execute("""
        SELECT t.wallet,t.mint,t.ts,t.quote,t.price,s.slot FROM trades t
        LEFT JOIN signatures s ON t.wallet=s.addr AND t.sig=s.sig WHERE t.side='buy'
    """):
        if (w, mint, ts) in valid and p > 0:
            prices[w][mint] = (ts, q, p, slot)
    for row in rows:
        a, b = prices[row["a"]], prices[row["b"]]
        gaps = []
        same_slot = 0
        delays = []
        matched = []
        for m in a.keys() & b.keys():
            t, q, p, slot = a[m]
            u, other_q, other_p, other_slot = b[m]
            if slot is not None and slot == other_slot:
                same_slot += 1
            if q == other_q and 0 < u - t <= 60:
                delays.append(u - t)
                gaps.append(other_p / p - 1)
                x = closed.get((row["a"], m, t))
                y = closed.get((row["b"], m, u))
                if x and y:
                    matched.append(
                        (float(x["gross"]), float(y["gross"]), int(x["end"]) <= u)
                    )
        row.update(
            matched_sol=len(matched),
            a_positive=sum(x > 0 for x, y, z in matched),
            b_positive=sum(y > 0 for x, y, z in matched),
            a_closed_by_b_entry=sum(z for x, y, z in matched),
        )
        row.update(
            same_slot=same_slot,
            median_delay_s=median(delays) if delays else None,
            comparable=len(gaps),
            higher=sum(g > 0 for g in gaps),
            median_gap_pct=100 * median(gaps) if gaps else None,
        )


if __name__ == "__main__":
    root = Path("ml/data/wallets/analysis")
    split = json.loads((root / "report.json").read_text())["model"]["split"]
    with (root / "entries.csv").open() as f:
        entries = list(csv.DictReader(f))
    rows = pairs(entries, split)
    db = sqlite3.connect(
        (root.parent / "history.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
    )
    with (root / "positions.csv").open() as f:
        price_gaps(rows, entries, db, csv.DictReader(f))
    db.close()
    write_csv(root / "pairs.csv", rows)
    print(len(rows))
