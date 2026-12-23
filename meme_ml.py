"""Memecoin research, isolated from trading. Only memo and prediction tables are written."""
import json
import sqlite3
import time
from collections import defaultdict, Counter
from contextlib import closing
from statistics import median

from rejection_ml import features, number
from meme_wallets import WalletIndex, coverage

TARGETS = {
    'fast': ['+25%', '+50%', 'Spadek ≥30%'],
    'path': ['+25% przed stopem', '+50% przed stopem', '×2 przed stopem', 'Stop jako pierwszy'],
    'late': ['×2', '×5', '×10', 'Spadek ≥70%'],
}
SIGNAL = .25


def enrich(x):
    age = x.get('age', -1)
    x['phase'] = ('unknown' if age < 0 or age >= 1e8 else 'launch' if age < 2 else
                  'early' if age < 10 else 'momentum' if age < 30 else 'older')
    if 'buys' in x and 'sells' in x and x['buys']+x['sells'] > 0:
        x['pressure'] = x['buys']/(x['buys']+x['sells'])
    if x.get('liq',0)>0 and 'volume' in x:
        x['turnover'] = x['volume']/x['liq']
    return x


def events(db, cutoff, end):
    rows = db.execute("""SELECT rejection_id,mint,pool,detected_at,reason_code,source,metadata_json
        FROM rejections WHERE detected_at BETWEEN ? AND ? AND mint!='' AND pool!=''
        AND (? > 0 OR rejection_id IN (SELECT id FROM candidate)) ORDER BY detected_at""",(cutoff,end,cutoff))
    for rid,m,p,t,reason,src,raw in rows:
        x = features(raw, reason, src)
        if x:
            yield rid,m,p,t,enrich(x)
    for rid,m,t,raw,audit in db.execute("""SELECT d.decision_id,d.mint,d.ts,d.features_json,a.entry_json
            FROM decisions d JOIN decision_audits a USING(decision_id)
            WHERE a.mode='PAPER' AND d.ts BETWEEN ? AND ? AND (? > 0 OR d.decision_id IN (SELECT id FROM candidate))""",(cutoff,end,cutoff)):
        f,a = json.loads(raw),json.loads(audit)
        info = dict(f, **(a.get('lab') or {}))
        info.update(price=a.get('entry_reference_price'), liq=a.get('liquidity_usd'),
                    age=f.get('token_age_min'),pc_m5=f.get('change_m5_pct'),pc_h1=f.get('change_h1_pct'))
        x = features(json.dumps(info), 'PAPER', f.get('source'))
        if x and m:
            snapshot = a.get('lab_ownership') or {}
            seen = number(snapshot.get('seen'))
            if seen is not None and 0 <= t-seen <= 3600:
                x.update({key:v for key,v in snapshot.items()
                          if key.startswith('w_') and number(v) is not None})
            yield rid,m,a.get('lab_pool'),t,enrich(x)


def label(kind, ticks, ref, liquidity):
    # All times are elapsed seconds. Never interpolate a missing leg.
    if kind != 'path':
        lo,hi = (15,70) if kind=='fast' else (1320,2100)
        for t,p,l in ticks:
            if lo <= t < hi:
                v = p/ref
                y = [v>=1.25,v>=1.5,v<=.7] if kind=='fast' else [v>=2,v>=5,v>=10,v<=.3]
                return t,y,None
        return
    seq = [(t,p,l) for t,p,l in ticks if 15<=t<=300 and l and l>0]
    times = [0]+[r[0] for r in seq]+[300]
    if len(seq)<10 or max(b-a for a,b in zip(times,times[1:]))>40:
        return
    peak = 1
    stopped = False
    for t,p,l in seq:
        if p<=.7*ref or (liquidity>0 and l<=.5*liquidity):
            stopped = True
            break
        peak = max(peak,p/ref)
    # $10, fill on next quote for entry and exit, including timeout.
    _,entry,depth = seq[0]
    net = None
    if depth >= 20/.03 and liquidity >= 20/.03:
        units = 9.95/(entry*(1.01+20/depth))
        exit_tick = seq[-1]
        for i,(_,p,l) in enumerate(seq[1:-1],1):
            if p>=1.5*entry or p<=.7*entry or l<=.5*depth:
                exit_tick = seq[i+1]
                break
        _,p,l = exit_tick
        gross = units*p
        net = gross*.995*max(0.,.99-2*gross/l)-10
    return 300,[peak>=1.25,peak>=1.5,peak>=2,stopped and peak<1.25],net


def dataset(db,store,root,now,paths=None):
    ticks = defaultdict(dict)
    def add(rid,ts,price,liq):
        p = number(price)
        if ts and ts<=now and p and p>0:
            ticks[rid][ts] = (p,number(liq))
    for row in db.execute("""SELECT r.rejection_id,o.observed_at,o.price_usd,o.liquidity_usd
        FROM observation_schedules o JOIN rejections r USING(rejection_id)
        WHERE o.status='done' AND o.outcome='OBSERVED' AND o.mint=r.mint AND o.pool=r.pool
        AND o.observed_at-r.detected_at BETWEEN 15 AND 2100"""):
        add(*row)
    for path in root.glob('rejection-watch-*/*.jsonl'):
        with path.open() as stream:
            for line in stream:
                try:
                    r=json.loads(line)
                    add(r['rejection_id'],r['observed_at'],r['price'],r.get('liquidity'))
                except (KeyError,ValueError,TypeError):
                    continue
    for sql in ('SELECT id,ts,price,liq FROM ticks','SELECT id,ts,price,liq FROM meme_ticks'):
        for row in store.execute(sql):
            add(*row)
    data = {k:{} for k in TARGETS}
    # Fetch only event IDs with known prices, including older observations.
    db.execute('CREATE TEMP TABLE IF NOT EXISTS candidate(id TEXT PRIMARY KEY)')
    with db:
        db.execute('DELETE FROM candidate')
        db.executemany('INSERT INTO candidate VALUES (?)',((i,) for i in ticks))
    for rid,m,p,t,x in events(db,0,now):
        if rid not in ticks:
            continue
        seq = sorted((ts-t,v,l) for ts,(v,l) in ticks[rid].items() if ts>t)
        for k,group in data.items():
            if m in group and group[m][0]<=t:
                continue
            outcome = label(k,seq,x['price'],x.get('liq',0))
            if outcome and t+outcome[0]<=now:
                elapsed,y,net=outcome
                group[m]=(t,t+elapsed,rid,x,y,net)
                if k=='path' and paths is not None:
                    paths[rid]=[(t+dt,v,l) for dt,v,l in seq if 15<=dt<=300 and l and l>0]
    return data


def fit(rows):
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.ensemble import ExtraTreesRegressor
    from sklearn.pipeline import make_pipeline
    model=make_pipeline(DictVectorizer(sparse=False),
                        ExtraTreesRegressor(n_estimators=80,min_samples_leaf=5,max_depth=10,
                                            max_features=.8,random_state=42,n_jobs=1))
    return model.fit([r[3] for r in rows],[r[4] for r in rows])


def score(kind,pairs,threshold=SIGNAL):
    stats=[]
    for i,name in enumerate(TARGETS[kind]):
        selected=[r for r,p in pairs if p[i]>=SIGNAL]
        stats.append([name,len(pairs),sum(r[4][i] for r,p in pairs),
                      len(selected),sum(r[4][i] for r in selected)])
    # One open position, no reinvestment. Always evaluate in event order.
    cash=peak=draw=0
    free=0
    net=[]
    if kind=='path':
        for r,p in sorted(pairs,key=lambda pair:pair[0][0]):
            if r[0]<free or p[1]<threshold or p[-1]>=SIGNAL or r[5] is None:
                continue
            free=r[1]
            net.append(r[5])
            cash+=net[-1]
            peak=max(peak,cash)
            draw=max(draw,peak-cash)
    return dict(stats=stats,n=len(net),wins=sum(v>0 for v in net),usd=round(cash,2),dd=round(draw,2),
                med=round(median(net),2) if net else None)


def train(data,now):
    models={}
    report=dict(updated=now,unique=len(set().union(*data.values())),groups={})
    for k,group in data.items():
        rows=sorted(group.values(),key=lambda r:r[0])
        item=dict(n=len(rows),paper=sum(r[3]['reason']=='PAPER' for r in rows),
                  phases=Counter(r[3]['phase'] for r in rows),
                  positives=[sum(r[4][j] for r in rows) for j in range(len(TARGETS[k]))])
        item['wallets'] = coverage(rows)
        report['groups'][k]=item
        if len(rows)<30:
            continue
        cut=rows[int(.8*len(rows))][0]
        past=[r for r in rows if r[1]<cut]
        test=[r for r in rows if r[0]>=cut]
        if len(past)>=20:
            preds=fit(past).predict([r[3] for r in test])
            item.update(train=len(past),back=score(k,list(zip(test,preds))))
            def without_wallets(r):
                return (*r[:3],{a:b for a,b in r[3].items() if not a.startswith('w_')},*r[4:])
            if item['wallets']['any']:
                base = fit([without_wallets(r) for r in past])
                old = base.predict([without_wallets(r)[3] for r in test])
                item['baseline'] = score(k,list(zip(test,old)))
            else:
                item['baseline'] = item['back']
        models[k]=fit(rows)
    return models,report


def observe(db,store,models,data,wallets):
    now=time.time()
    fresh=sorted(events(db,now-30,now),key=lambda r:r[3])
    for _,mint,_,ts,x in fresh:
        wallets.attach(mint,ts,x)
    with store:
        for k,model in models.items():
            batch=[r for r in fresh if r[1] not in data[k] and not store.execute(
                'SELECT 1 FROM meme_wallet_predictions WHERE kind=? AND mint=?',(k,r[1])).fetchone()]
            if not batch:
                continue
            probs=model.predict([r[4] for r in batch])
            for (rid,m,_,t,x),pred in zip(batch,probs):
                ts=time.time()
                if ts-t < 15:
                    store.execute('INSERT OR IGNORE INTO meme_wallet_predictions VALUES(?,?,?,?,?)',
                                  (k,m,rid,ts,json.dumps(pred.tolist())))


def evaluate(store,data,report):
    for k,item in report['groups'].items():
        pairs=[]
        count=0
        for m,rid,ts,raw in store.execute('SELECT mint,id,ts,p FROM meme_wallet_predictions WHERE kind=?',(k,)):
            count+=1
            r=data[k].get(m)
            if r and r[2]==rid and r[0]<=ts<min(r[0]+15,r[1]):
                pairs.append((r,json.loads(raw)))
        item.update(saved=count,forward=score(k,pairs))
        if k == 'path' and 'started' in report:
            fresh = [(r,p) for r,p in pairs if r[0] >= report['started']]
            item['variants'] = []
            for level in (25,35,45):
                result = score(k,fresh,level/100)
                result.pop('stats')
                item['variants'].append(dict(level=level, assessed=len(fresh), **result))


def run(log,root,path):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db, closing(
            sqlite3.connect(root/'strategy-lab.sqlite3',timeout=5)) as store:
        store.executescript("""CREATE TABLE IF NOT EXISTS meme_wallet_predictions(
            kind TEXT,mint TEXT,id TEXT,ts REAL,p TEXT,PRIMARY KEY(kind,mint));
            CREATE TABLE IF NOT EXISTS meme_ticks(id TEXT,ts REAL,price REAL,liq REAL,PRIMARY KEY(id,ts));""")
        with store:
            store.execute("CREATE TABLE IF NOT EXISTS paper_epochs(name TEXT PRIMARY KEY, started REAL)")
            store.execute("INSERT OR IGNORE INTO paper_epochs VALUES('path_v2',?)",(time.time(),))
        started = store.execute("SELECT started FROM paper_epochs WHERE name='path_v2'").fetchone()[0]
        import threading,dev_tracker,dev_exits
        with store:
            store.execute("INSERT OR IGNORE INTO paper_epochs VALUES('dev_v1',?)",(time.time(),))
        dev_start=store.execute("SELECT started FROM paper_epochs WHERE name='dev_v1'").fetchone()[0]
        threading.Thread(target=dev_tracker.run,args=(log,root,path),daemon=True,name='paper-dev').start()
        wallets = WalletIndex()
        refresh=0
        while True:
            try:
                wallets.refresh(db)
                wallets.refresh_lab(root)
                if time.time()>=refresh:
                    now=time.time()
                    paths={}
                    data=dataset(db,store,root,now,paths)
                    for group in data.values():
                        for mint,row in group.items():
                            wallets.attach(mint,row[0],row[3])
                    models,report=train(data,now)
                    report['started'] = started
                    try:
                        report['dev']=dev_exits.report(root,store,data['path'],paths,wallets,dev_start)
                    except Exception:
                        log.exception('Dev PAPER comparison failed')
                    report['last_wallet_flow'] = wallets.latest_flow
                    report['wallet_tokens'] = len({mint for group in data.values()
                        for mint,r in group.items() if any(key.startswith('w_') for key in r[3])})
                    refresh=time.time()+300
                observe(db,store,models,data,wallets)
                evaluate(store,data,report)
                try:
                    report['tracker']=dev_exits.status(root)
                except Exception:
                    log.exception('Dev PAPER status failed')
                tmp=root/'meme-ml.tmp'
                tmp.write_text(json.dumps(report,allow_nan=False))
                tmp.replace(root/'meme-ml.json')
            except Exception:
                log.exception('Memecoin PAPER model failed')
                time.sleep(30)
            time.sleep(5)
