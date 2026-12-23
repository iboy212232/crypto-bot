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
GMGN = ('smart_money_count','kol_count','rug_ratio','bundler_rate')
RUGCHECK = ('rugcheck_score','lp_locked_pct_max','mint_authority_set','freeze_authority_set',
            'pump_suffix','deployer_prior_launches')
SQL = """SELECT d.decision_id,d.mint,d.ts,d.strategy,d.features_json,a.entry_json,
         d.labelled_at,d.net_return_pct,{intel} FROM decisions d JOIN decision_audits a USING(decision_id)
         WHERE a.mode='PAPER' AND d.ts>=? ORDER BY d.ts"""
DDL = """CREATE TABLE IF NOT EXISTS paired_v1(
    id TEXT PRIMARY KEY, entry REAL, predicted REAL, cutoff REAL, arm TEXT,
    base REAL, candidate REAL, risk REAL, closed REAL, net REAL, extra REAL)"""


def prepare(store):
    store.execute(DDL)
    if 'extra' not in [r[1] for r in store.execute('PRAGMA table_info(paired_v1)')]:
        store.execute('ALTER TABLE paired_v1 ADD COLUMN extra REAL')


def entries(db,since):
    # The bot creates token_intel with its first PAPER entry.
    known=db.execute("SELECT 1 FROM sqlite_master WHERE name='token_intel'").fetchone()
    intel='(SELECT intel_json FROM token_intel i WHERE i.decision_id=d.decision_id)' if known else 'NULL'
    return db.execute(SQL.format(intel=intel),(since,)).fetchall()


def intel_features(f,raw):
    """RugCheck and GMGN values saved with the decision. Unknown stays absent."""
    info=json.loads(raw) if raw else {}
    x={}
    for source,keys in ((f,GMGN),(info,RUGCHECK)):
        for key in keys:
            v=number(source.get(key))
            if v is not None:
                x[key]=v
                x[key+'_known']=1
    # Without a score there was no report, so an empty risk list means nothing.
    if 'rugcheck_score' in x:
        x['danger_count']=len(info.get('risk_danger') or [])
        x.update({'risk:'+name:1 for name in info.get('risk_names') or []})
    if info.get('launchpad'):
        x['launchpad']=info['launchpad']
    return x


def vector(row, enhanced):
    """Variants: 0 base, 1 enhanced (also used by the tournament), 2 with RugCheck and GMGN."""
    _,_,ts,arm,raw,audit,*_ = row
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
    if enhanced==2:
        x.update(intel_features(f,row[8]))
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
    for enhanced in (0,1,2):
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
    return dict(n=len(pairs),wins=sum(r[-1]>0 for r in pairs),
                brier=[round(mean((r[i]-int(r[-1]>0))**2 for r in pairs),5)
                       for i in range(len(pairs[0])-1)])


def history(rows):
    closed=[r for r in rows if r[6] and number(r[7]) is not None]
    if len(closed)<100:
        return dict(n=0)
    cut=closed[int(.8*len(closed))][2]
    test=[r for r in closed if r[2]>=cut]
    bundle=train(rows,cut)
    if not bundle:
        return dict(n=0)
    out=metrics([(*(float(p[0]) for p in ps),r[7]) for *ps,r in zip(*predict(bundle,test),test)])
    known=[intel_features(json.loads(r[4]),r[8]) for r in closed]
    out['coverage']=dict(n=len(closed),rugcheck=sum('rugcheck_score' in x for x in known),
                         gmgn=sum(any(k in x for k in GMGN) for x in known))
    return out


def record(store,bundle,rows):
    pending=[r for r in rows if r[2]>=bundle[0] and r[6] is None and not
             store.execute('SELECT 1 FROM paired_v1 WHERE id=?',(r[0],)).fetchone()]
    if pending:
        a,b,c=predict(bundle,pending)
        with store:
            for r,p,q,e in zip(pending,a,b,c):
                store.execute('INSERT OR IGNORE INTO paired_v1 VALUES(?,?,?,?,?,?,?,?,NULL,NULL,?)',
                              (r[0],r[2],time.time(),bundle[0],r[3],float(p[0]),float(q[0]),float(q[1]),float(e[0])))


def settle(db,store):
    with store:
        for rid,ts in store.execute('SELECT id,predicted FROM paired_v1 WHERE closed IS NULL').fetchall():
            row=db.execute('SELECT labelled_at,net_return_pct FROM decisions WHERE decision_id=?',(rid,)).fetchone()
            if row and row[0] is not None:
                store.execute('UPDATE paired_v1 SET closed=?,net=? WHERE id=?',
                              (row[0],number(row[1]) if ts<row[0] else None,rid))


def report(store,bundle,back):
    rows=store.execute('SELECT entry,arm,base,candidate,risk,closed,net,extra FROM paired_v1 ORDER BY entry DESC').fetchall()
    return dict(updated=time.time(),cutoff=bundle[0],train=bundle[1],back=back,
                recent=rows[:8],saved=len(rows),pending=sum(r[5] is None for r in rows),
                forward=metrics([(r[2],r[3],r[6]) for r in rows if r[6] is not None]),
                intel=metrics([(r[2],r[3],r[7],r[6]) for r in rows if r[6] is not None and r[7] is not None]))


def refit(rows,now):
    return train(rows,now),history(rows)


def run(log,root,path):
    with ThreadPoolExecutor(max_workers=1) as pool, closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db, closing(
            sqlite3.connect(root/'paper-reactions.sqlite3')) as store:
        prepare(store)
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
                    rows=entries(db,now-WEEK)
                    future=pool.submit(refit,rows,now)
                    refresh=now+300
                if bundle:
                    record(store,bundle,entries(db,now-30))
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
