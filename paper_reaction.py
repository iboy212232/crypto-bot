"""Side-by-side PAPER forecasts. The trading loop only wakes the reader."""
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
import time
from collections import Counter
from contextlib import closing
from statistics import mean

from rejection_ml import number

WAKE = threading.Event()
WEEK = 7*86400
SQL = """SELECT d.decision_id,d.mint,d.ts,d.strategy,d.features_json,a.entry_json,
         d.labelled_at,d.net_return_pct FROM decisions d JOIN decision_audits a USING(decision_id)
         WHERE a.mode='PAPER' AND d.ts>=? ORDER BY d.ts"""
DDL = """CREATE TABLE IF NOT EXISTS paired_v1(
    id TEXT PRIMARY KEY, entry REAL, predicted REAL, cutoff REAL, arm TEXT,
    base REAL, candidate REAL, risk REAL, closed REAL, net REAL)"""


def vector(row, enhanced):
    _,_,ts,arm,raw,audit,_,_ = row
    f,a = json.loads(raw),json.loads(audit)
    x = dict(strategy=arm or '?',source=f.get('source') or '?')
    for key in ('liquidity_usd','token_age_min','change_m5_pct','change_h1_pct',
                'price_usd','buys','sells','buyers','sellers','holder_count'):
        v = number(f.get(key))
        if v is not None:
            x[key]=v
            x[key+'_known']=1
    if enhanced:
        depth=x.get('liquidity_usd',0)
        size=number(a.get('position_usd'))
        if depth>0 and size and size>0:
            x['size_to_depth']=size/depth
        if 'buys' in x and 'sells' in x:
            x['pressure']=x['buys']/max(1,x['buys']+x['sells'])
        for key in ('growth','volume','acceleration'):
            v=number((a.get('lab') or {}).get(key))
            if v is not None:
                x[key]=v
                x[key+'_known']=1
        owner=a.get('lab_ownership') or {}
        if 0<=ts-owner.get('seen',-1)<=3600:
            x.update({k:v for k,v in owner.items() if k.startswith('w_') and number(v) is not None})
    return x


def train(rows,cutoff):
    from sklearn.ensemble import ExtraTreesRegressor
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.pipeline import make_pipeline
    past=[r for r in rows if cutoff-WEEK<=r[2]<cutoff and r[6] and
          r[2]<=r[6]<cutoff and number(r[7]) is not None]
    if len(past)<60:
        return None
    counts=Counter(r[1] for r in past)
    weights=[2**((r[2]-cutoff)/172800)/counts[r[1]] for r in past]
    y=[[int(r[7]>0),int(r[7]<=-30)] for r in past]
    models=[]
    for enhanced in (False,True):
        model=make_pipeline(DictVectorizer(sparse=False),ExtraTreesRegressor(
            n_estimators=80,min_samples_leaf=15 if enhanced else 5,
            max_depth=7 if enhanced else 10,max_features=.8,random_state=42,n_jobs=1))
        model.fit([vector(r,enhanced) for r in past],y,
                  extratreesregressor__sample_weight=weights if enhanced else None)
        models.append(model)
    return cutoff,len(past),models


def predict(bundle,rows):
    return [model.predict([vector(r,i) for r in rows]) for i,model in enumerate(bundle[2])]


def metrics(pairs):
    if not pairs:
        return dict(n=0)
    return dict(n=len(pairs),wins=sum(net>0 for _,_,net in pairs),
                brier=[round(mean((r[i]-int(r[2]>0))**2 for r in pairs),5) for i in (0,1)])


def history(rows):
    closed=[r for r in rows if r[6] and number(r[7]) is not None]
    if len(closed)<100:
        return dict(n=0)
    cut=closed[int(.8*len(closed))][2]
    test=[r for r in closed if r[2]>=cut]
    bundle=train(rows,cut)
    if not bundle:
        return dict(n=0)
    a,b=predict(bundle,test)
    return metrics([(float(p[0]),float(q[0]),r[7]) for p,q,r in zip(a,b,test)])


def record(store,bundle,rows):
    pending=[r for r in rows if r[2]>=bundle[0] and r[6] is None and not
             store.execute('SELECT 1 FROM paired_v1 WHERE id=?',(r[0],)).fetchone()]
    if pending:
        a,b=predict(bundle,pending)
        with store:
            for r,p,q in zip(pending,a,b):
                store.execute('INSERT OR IGNORE INTO paired_v1 VALUES(?,?,?,?,?,?,?,?,NULL,NULL)',
                              (r[0],r[2],time.time(),bundle[0],r[3],float(p[0]),float(q[0]),float(q[1])))


def settle(db,store):
    with store:
        for rid,ts in store.execute('SELECT id,predicted FROM paired_v1 WHERE closed IS NULL').fetchall():
            row=db.execute('SELECT labelled_at,net_return_pct FROM decisions WHERE decision_id=?',(rid,)).fetchone()
            if row and row[0] is not None:
                store.execute('UPDATE paired_v1 SET closed=?,net=? WHERE id=?',
                              (row[0],number(row[1]) if ts<row[0] else None,rid))


def report(store,bundle,back):
    rows=store.execute('SELECT entry,arm,base,candidate,risk,closed,net FROM paired_v1 ORDER BY entry DESC').fetchall()
    return dict(updated=time.time(),cutoff=bundle[0],train=bundle[1],back=back,
                recent=rows[:8],saved=len(rows),pending=sum(r[5] is None for r in rows),
                forward=metrics([(r[2],r[3],r[6]) for r in rows if r[6] is not None]))


def refit(rows,now):
    return train(rows,now),history(rows)


def run(log,root,path):
    with ThreadPoolExecutor(max_workers=1) as pool, closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db, closing(
            sqlite3.connect(root/'paper-reactions.sqlite3')) as store:
        store.execute(DDL)
        bundle=future=None
        refresh=write=0
        while True:
            try:
                now=time.time()
                if future and future.done():
                    completed,future=future,None
                    new,back=completed.result()
                    if new:
                        bundle=new
                if now>=refresh and future is None:
                    rows=db.execute(SQL,(now-WEEK,)).fetchall()
                    future=pool.submit(refit,rows,now)
                    refresh=now+300
                if bundle:
                    record(store,bundle,db.execute(SQL,(now-30,)).fetchall())
                    if now>=write:
                        settle(db,store)
                        tmp=root/'paper-reactions.tmp'
                        tmp.write_text(json.dumps(report(store,bundle,back),allow_nan=False))
                        tmp.replace(root/'paper-reactions.json')
                        write=now+5
            except Exception:
                log.exception('PAPER paired forecast failed')
                time.sleep(10)
            WAKE.wait(.5)
            WAKE.clear()
