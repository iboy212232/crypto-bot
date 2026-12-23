"""Passive rejection research. No trading imports or trading DB writes."""
import json
import math
import sqlite3
import time
from statistics import median
from contextlib import closing
from pathlib import Path

# Each band holds one observer horizon (5, 15, 30, 60 min).
BANDS = ((3, 10), (10, 22), (22, 35), (50, 80))
LEVELS = (50, 100, 200)
FIELDS = ('price', 'liq', 'age', 'sells', 'buyers', 'buys', 'sellers',
          'pc_m5', 'pc_h1', 'volume', 'acceleration', 'growth')
SIGNAL = .25


def number(value):
    try:
        v = float(value)
        return v if math.isfinite(v) and abs(v) < 1e30 else None
    except (ValueError, TypeError, OverflowError):
        return None


def features(raw, reason, source):
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return
    if not isinstance(data, dict) or (number(data.get('price')) or 0) <= 0:
        return
    x = {'reason': str(reason), 'source': str(source)}
    for k in FIELDS:
        value = number(data.get(k))
        if value is not None:
            x[k] = value
            x[k + '_known'] = 1
    return x


def history(db, root, now):
    # Use the actual elapsed time, never the requested schedule.
    result = {}
    def add(rid, mint, ts, reason, source, raw, observed, price, liq):
        price = number(price)
        if not mint or not observed or observed > now or not price or price <= 0:
            return
        minutes = (observed-ts)/60
        for band in BANDS:
            if band[0] <= minutes < band[1]:
                key = (band, mint)
                if key in result and (ts, observed) >= result[key][:2]:
                    return
                x = features(raw, reason, source)
                if x:
                    result[key] = (ts, observed, rid, x, price/x['price'], number(liq))
                return

    for row in db.execute("""SELECT r.rejection_id,r.mint,r.detected_at,r.reason_code,
            r.source,r.metadata_json,o.observed_at,o.price_usd,o.liquidity_usd
            FROM observation_schedules o JOIN rejections r USING(rejection_id)
            WHERE o.status='done' AND o.outcome='OBSERVED' AND o.price_usd>0
            AND o.mint=r.mint AND o.pool=r.pool"""):
        add(*row)
    primary = len(result)
    for path in sorted(root.glob('rejection-watch-*/*-lab.jsonl')):
        with path.open() as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    if not row.get('price') or row['horizon_sec'] < 180:
                        continue
                    entry = db.execute("""SELECT rejection_id,mint,detected_at,reason_code,
                        source,metadata_json FROM rejections WHERE rejection_id=? AND mint=?
                        AND pool=?""", (row['rejection_id'], row['mint'], row['pool'])).fetchone()
                    if entry:
                        add(*entry, row['observed_at'], row['price'], row.get('liquidity'))
                except (KeyError, ValueError, TypeError):
                    continue
    return result, len(result)-primary


def fit(rows):
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.pipeline import make_pipeline
    model = make_pipeline(DictVectorizer(sparse=False),
                          RandomForestRegressor(n_estimators=64, min_samples_leaf=12,
                                                max_depth=9, max_features=.6,
                                                random_state=21, n_jobs=1))
    return model.fit([r[3] for r in rows],
                     [[int(r[4] >= 1+l/100) for l in LEVELS] for r in rows])


def paper(row):
    # Synthetic $10 round trip. No exit liquidity means unknown execution.
    _, _, _, x, ratio, exit_liq = row
    if not exit_liq or exit_liq <= 0 or x.get('liq', 0) <= 0:
        return None
    slip = .01 + 20/x['liq']
    if slip > .04:
        return None
    gross = 10*.995*ratio/(1+slip)
    return gross*.995*(1-min(.99, .01+2*gross/exit_liq))-10


def metrics(rows, predictions):
    output = []
    for i, level in enumerate(LEVELS):
        positives = [r for r,p in zip(rows, predictions) if p[i] >= SIGNAL]
        net = [v for r in positives if (v := paper(r)) is not None]
        def hits(sample):
            return sum(r[4] >= 1+level/100 for r in sample)
        output.append([level,len(rows),hits(rows),len(positives),hits(positives),
                       len(net),round(median(net),2) if net else None])
    return output


def train(db, root, now):
    data, extra = history(db, root, now)
    models, results = {}, []
    for band in BANDS:
        rows = sorted((r for (b,_),r in data.items() if b == band), key=lambda r:r[0])
        if len(rows) < 60:
            continue
        cutoff = rows[int(.8*len(rows))][0]
        past = [r for r in rows if r[1] < cutoff]
        test = [r for r in rows if r[0] >= cutoff]
        if len(past) < 30:
            continue
        preds = fit(past).predict([r[3] for r in test])
        models[band] = fit(rows)
        results.append(dict(band=band, n=len(rows), train=len(past),
                            test=metrics(test,preds)))
    return models, data, dict(updated=now, extra=extra, total=len(data),
                              tokens=len({m for b,m in data}), bands=results)


def predict(db, store, models, data):
    now = time.time()
    batch = []
    for rid,mint,ts,reason,source,raw in db.execute("""SELECT rejection_id,mint,
            detected_at,reason_code,source,metadata_json FROM rejections
            WHERE detected_at BETWEEN ? AND ? ORDER BY detected_at""",(now-90,now)):
        x = features(raw,reason,source)
        if mint and x:
            batch.append((rid,mint,x))
    for band,model in models.items():
        fresh = [(rid,m,x) for rid,m,x in batch if (band,m) not in data and
                 not store.execute('SELECT 1 FROM forecasts WHERE band=? AND mint=?',
                                   (band[0],m)).fetchone()]
        if fresh:
            preds = model.predict([x for _,_,x in fresh])
            with store:
                store.executemany('INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?,?)',
                    [(band[0],m,rid,time.time(),json.dumps(p.tolist()))
                     for (rid,m,_),p in zip(fresh,preds)])


def forward(store, data, report):
    for item in report['bands']:
        band = item['band']
        rows, preds = [], []
        count = 0
        for mint,rid,ts,p in store.execute(
                'SELECT mint,rid,ts,p FROM forecasts WHERE band=?',(band[0],)):
            count += 1
            r = data.get((band,mint))
            if r and r[2] == rid and r[0] <= ts < r[1]:
                rows.append(r)
                preds.append(json.loads(p))
        item.update(saved=count, forward=metrics(rows,preds))


def run(log, root, path):
    refresh = 0
    with closing(sqlite3.connect(root/'rejection-ml.sqlite3')) as store:
        store.execute("""CREATE TABLE IF NOT EXISTS forecasts(
            band INTEGER,mint TEXT,rid TEXT,ts REAL,p TEXT,PRIMARY KEY(band,mint))""")
        while True:
            try:
                with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
                    if time.time() >= refresh:
                        models, data, report = train(db,root,time.time())
                        refresh = time.time()+900
                    predict(db,store,models,data)
                forward(store,data,report)
                tmp = root/'rejection-ml.tmp'
                tmp.write_text(json.dumps(report,allow_nan=False))
                tmp.replace(root/'rejection-ml.json')
            except Exception:
                log.exception('PAPER rejection model failed')
            time.sleep(30)
