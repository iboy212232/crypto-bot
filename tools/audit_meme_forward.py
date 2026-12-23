"""Forward audit for meme_ml. Run in /app with python -B -m tools.audit_meme_forward."""
import json
import sqlite3
import time
from pathlib import Path
from statistics import median

import meme_ml


def audit():
    root = Path('/app/data')
    db = sqlite3.connect('file:/app/db/ml_events.sqlite3?mode=ro', uri=True)
    store = sqlite3.connect('file:/app/data/strategy-lab.sqlite3?mode=ro', uri=True)
    try:
        rows = meme_ml.dataset(db, store, root, time.time())['path']
    finally:
        db.close()
    pairs = []
    for mint, rid, ts, raw in store.execute(
            "SELECT mint,id,ts,p FROM meme_wallet_predictions WHERE kind='path'"):
        r = rows.get(mint)
        if r and r[2] == rid and r[0] <= ts < r[0]+15:
            pairs.append((r, json.loads(raw)))
    store.close()
    pairs.sort(key=lambda pair: pair[0][0])
    print(meme_ml.score('path', pairs))
    for threshold in (.25, .35, .45, .55):
        free = 0
        trades = []
        for r, p in pairs:
            if r[0] < free or p[1] < threshold or p[-1] >= .25 or r[5] is None:
                continue
            free = r[1]
            trades.append(r)
        if trades:
            pnls = sorted(r[5] for r in trades)
            print(threshold, len(trades), 'wins', sum(x>0 for x in pnls),
                  'median', round(median(pnls),2), 'net', round(sum(pnls),2),
                  'without best 3', round(sum(pnls[:-3]),2),
                  'top', [round(x,2) for x in pnls[-5:]])
            for half in (trades[:len(trades)//2], trades[len(trades)//2:]):
                print("chronological half", len(half), round(sum(r[5] for r in half), 2))
    for part in (pairs[:len(pairs)//2], pairs[len(pairs)//2:]):
        print(meme_ml.score('path',part))


if __name__ == '__main__':
    audit()
