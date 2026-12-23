"""Passive 24h sample from existing scans. No API calls or trading database writes."""
import bisect
import json
import math
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

HORIZONS = (15, 30, 60, 300, 900, 1800, 3600)


def samples(db, now, seen):
    quotes = defaultdict(list)
    for mint, pool, ts, price, liq in db.execute(
        'SELECT mint,pool,ts,price,liq_usd FROM scan_events '
        'WHERE ts BETWEEN ? AND ? AND price>0 ORDER BY ts,id', (now-600, now)
    ):
        if mint and pool and math.isfinite(price):
            quotes[mint, pool].append((ts, price, liq))
    for rid, mint, pool, ts, reason, raw in db.execute(
        'SELECT rejection_id,mint,pool,detected_at,reason_code,metadata_json '
        'FROM rejections WHERE detected_at BETWEEN ? AND ?', (now-4200, now)
    ):
        try:
            ref = float(json.loads(raw)['price'])
        except (ValueError, KeyError, TypeError):
            continue
        if not mint or not pool or not math.isfinite(ref) or ref <= 0:
            continue
        ticks = quotes.get((mint, pool), [])
        for horizon in HORIZONS:
            key = rid, horizon
            due = ts + horizon
            if key in seen or due > now or due < now-600:
                continue
            i = bisect.bisect_left(ticks, (due,))
            tolerance = 10 if horizon <= 60 else 60
            if i < len(ticks) and ticks[i][0] <= due + tolerance:
                observed, price, liq = ticks[i]
            elif now >= due + tolerance + 30:
                observed = price = liq = None
            else:
                continue
            seen[key] = ts
            yield dict(rejection_id=rid, mint=mint, pool=pool, reason=reason,
                       detected_at=ts, reference=ref, horizon_sec=horizon,
                       observed_at=observed, price=price, liquidity=liq,
                       gross_pct=100*(price/ref-1) if price else None)


def watch(db_path, output, seconds, previous=None):
    db = sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True)
    seen = {}
    if previous:
        with previous.open(encoding='utf-8') as stream:
            for line in stream:
                row = json.loads(line)
                seen[row['rejection_id'], row['horizon_sec']] = row['detected_at']
    deadline = time.monotonic() + seconds
    with output.open('x', encoding='utf-8') as stream:
        while True:
            now = time.time()
            seen = {key: ts for key, ts in seen.items() if ts >= now-4200}
            for record in samples(db, now, seen):
                stream.write(json.dumps(record, allow_nan=False) + '\n')
            stream.flush()
            if time.monotonic() >= deadline:
                break
            time.sleep(min(30, max(0, deadline-time.monotonic())))


if __name__ == '__main__':
    previous = Path(sys.argv[3]) if len(sys.argv) > 3 else None
    remaining = 86400 if not previous else previous.with_name('watch.py').stat().st_mtime + 86400 - time.time()
    if remaining > 0:
        watch(Path(sys.argv[1]), Path(sys.argv[2]), remaining, previous)
