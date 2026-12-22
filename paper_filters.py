"""Passive forward comparison. Never issues signals or changes the ledger."""
import json
import math
import sqlite3
import time
from pathlib import Path


def report(db, start):
    groups = {name: [] for name in ('baseline', 'liq_10000', 'slip_4pct', 'both')}
    pending = invalid = 0
    with sqlite3.connect(Path(db).resolve().as_uri() + '?mode=ro', uri=True) as con:
        rows = con.execute("""SELECT a.entry_json,d.net_return_pct,d.labelled_at
            FROM decisions d JOIN decision_audits a USING(decision_id)
            WHERE a.mode='PAPER' AND d.ts>=?""", (start,)).fetchall()
    con.close()
    for raw, result, closed in rows:
        if closed is None:
            pending += 1
            continue
        if result is None or not math.isfinite(result):
            invalid += 1
            continue
        groups['baseline'].append(result)
        try:
            entry = json.loads(raw)
            liq, size = float(entry['liquidity_usd']), float(entry['position_usd'])
            if not (0 < liq < math.inf and 0 < size < math.inf):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            invalid += 1
            continue
        liquid = liq >= 10000
        low_cost = .01 + 2 * size / liq <= .04
        if liquid:
            groups['liq_10000'].append(result)
        if low_cost:
            groups['slip_4pct'].append(result)
        if liquid and low_cost:
            groups['both'].append(result)
    return dict(start=start, updated=time.time(), pending=pending, invalid=invalid,
                groups={k: dict(n=len(v), wins=sum(x > 0 for x in v),
                                mean_net_pct=sum(v)/len(v) if v else None)
                        for k, v in groups.items()})


def run(log):
    path = Path('/app/data/paper-filters-20261221.json')
    start = json.loads(path.read_text())['start'] if path.exists() else time.time()
    while True:
        try:
            tmp = path.with_suffix('.tmp')
            tmp.write_text(json.dumps(report('/app/db/ml_events.sqlite3', start), indent=2))
            tmp.replace(path)
        except Exception:
            log.exception('PAPER filter report failed')
        time.sleep(30)
