"""Passive PAPER lab. No order execution, no writes to the trading stores."""
import json
import paper_reaction
import lab_tournament
import lab_trades
import lab_wallet_feed
import math
import re
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import closing
from pathlib import Path
from statistics import mean

ROOT = Path('/app/data')
DB = Path('/app/db')
REPORT = ROOT / 'strategy-lab.json'
CACHE = {}
LEVELS = (50, 100, 200)
WEEK = 7*86400


def num(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None


def flow(source, pool, volumes, buyers):
    """Compare rolling five-minute volume with preceding 55 minutes."""
    try:
        v, h = num(volumes.get('m5')), num(volumes.get('h1'))
        ratio = 11*v/(h-v) if v is not None and h is not None and h > v >= 0 else None
        now = time.monotonic()
        if len(CACHE) > 4000:
            CACHE.clear()
        q = CACHE.setdefault((source, pool), deque(maxlen=80))
        b = num(buyers)
        prev = next((x for ts, x in reversed(tuple(q)) if 45 <= now-ts <= 120), None)
        if b is not None and (not q or now-q[-1][0] >= 3):
            q.append((now, b))
        return dict(volume=v, acceleration=ratio, growth=b-prev if b is not None and prev is not None else None)
    except Exception:
        return {}


def read(name, sql, args):
    with closing(sqlite3.connect((DB/name).as_uri()+'?mode=ro', uri=True, timeout=2)) as c:
        c.row_factory = sqlite3.Row
        return [dict(row) for row in c.execute(sql, args)]


def entries(start):
    trades = {x['decision_id']: x for x in read('trades.sqlite3',
        "SELECT decision_id,pool,name,pnl_usd FROM trades WHERE exit_ts>=? AND mode='PAPER'", (start-60,))}
    rows = read('ml_events.sqlite3', """SELECT d.decision_id,d.ts,d.mint,d.strategy,d.labelled_at,d.net_return_pct,a.entry_json
        FROM decisions d JOIN decision_audits a USING(decision_id)
        WHERE a.mode='PAPER' AND d.ts>=? ORDER BY d.ts""", (start,))
    out = []
    for r in rows:
        a = json.loads(r.pop('entry_json'))
        t = trades.get(r['decision_id'], {})
        f = a.get('signal_features') or {}
        size, liq, ref = [num(a.get(k)) for k in ('position_usd','liquidity_usd','entry_reference_price')]
        if not all(x and x > 0 for x in (size, liq, ref)):
            continue
        b, s = num(f.get('buys')), num(f.get('sells'))
        pressure = b/(b+s) if b is not None and s is not None and b+s>0 else None
        ret = num(r['net_return_pct'])
        lab = a.get('lab') or {}
        out.append(dict(id=r['decision_id'], ts=r['ts'], end=r['labelled_at'], mint=r['mint'],
            name=t.get('name') or a.get('lab_name') or r['mint'][:9], pool=a.get('lab_pool') or t.get('pool'),
            arm=r['strategy'], size=size, liq=liq, ref=ref, slip=1+200*size/liq, age=num(f.get('token_age_min')),
            ret=ret, usd=t.get('pnl_usd') if t.get('pnl_usd') is not None else (size*ret/100 if ret is not None else None),
            pressure=pressure, vol=num(lab.get('volume')), accel=num(lab.get('acceleration')), growth=num(lab.get('growth'))))
    return out


def variants(rows):
    checks = [
        ('Bez zmian', lambda r: True), ('Płynność ≥ 10 tys. USD', lambda r:r['liq']>=10000),
        ('Poślizg ≤ 4%', lambda r:r['slip']<=4), ('Oba filtry', lambda r:r['liq']>=10000 and r['slip']<=4),
        ('Mniejsza pozycja', lambda r: True),
        ('Tempo wolumenu ≥ 2×', lambda r: None if r['accel'] is None else r['accel']>=2),
        ('Więcej kupujących', lambda r: None if r['growth'] is None else r['growth']>0),
        ('Zakupy ≥ 60%', lambda r: None if r['pressure'] is None else r['pressure']>=.6),
        ('Płynność ≥ 20 tys. USD', lambda r:r['liq']>=20000),
        ('Pozycja < 1% płynności', lambda r:r['size']<.01*r['liq'])]
    results = []
    for i,(name, test) in enumerate(checks):
        curve, kept, omitted, comparable, reference = [0], [], [], [], [0]
        for r in rows:
            ok = test(r)
            amount = 0
            if ok is not None:
                comparable.append(r['usd'])
                if ok:
                    factor = min(1, .015*r['liq']/r['size']) if i==4 else 1
                    amount = r['usd']*factor
                    kept.append((r['ret'], amount))
                else:
                    omitted.append(r)
            curve.append(curve[-1]+amount)
            reference.append(reference[-1]+(r['usd'] if ok is not None else 0))
        results.append(dict(name=name, n=len(kept), available=len(comparable), wins=sum(x>0 for x,_ in kept),
            avg=mean(x for x,_ in kept) if kept else None,
            curve=lab_tournament.thin([round(x,2) for x in curve]),
            reference=lab_tournament.thin([round(x,2) for x in reference]),delta=curve[-1]-sum(comparable), missed=sum(r['usd']>0 for r in omitted),
            lost=sum(max(0,r['usd']) for r in omitted), saved=-sum(min(0,r['usd']) for r in omitted),
            top=sorted([r for r in omitted if r['usd']>0],key=lambda r:-r['usd'])[:5]))
    return results


def buckets(rows):
    groups = []
    for field,title,cuts in [('liq','Płynność USD',[5000,10000,20000]),('age','Wiek w min',[5,30,120]),('vol','Wolumen 5 min USD',[1000,10000,50000])]:
        by = defaultdict(list)
        for r in rows:
            v = r[field]
            k = -1 if v is None or (field=='age' and v>=1e8) else sum(v>=a for a in cuts)
            by[k].append(r)
        for k in sorted(by):
            label = 'Brak danych' if k<0 else ('< '+str(cuts[0]) if not k else
                    ('≥ '+str(cuts[-1]) if k==len(cuts) else f'{cuts[k-1]} – < {cuts[k]}'))
            data=by[k]
            groups.append([title,label,len(data),sum(r['usd']>0 for r in data),mean(r['ret'] for r in data),sum(r['usd'] for r in data)])
    return groups


def simulate(r, ticks, trailing):
    paid=r['ref']*(1+r['slip']/100)
    units=.995*r['size']/paid
    peak=paid
    for _,price,liq in ticks:
        peak=max(peak,price)
        collapse=liq < .5*r['liq']
        profit=peak>=1.25*paid and (not trailing or price<=.85*peak)
        if collapse or price<=paid*.9 or profit:
            break
    slip=min(.99,.01+2*units*price/max(liq,1))
    return units*price*(1-slip)*.995*(.5 if collapse else 1)-r['size']


def vector(r):
    vals=[math.log1p(r['liq'])/3,math.log1p(max(0,r['age'] or 0))/3,r['slip']/5,
          r['pressure'],min(5,r['accel'])/3 if r['accel'] is not None else None,
          math.tanh(r['growth']/10) if r['growth'] is not None else None]
    return [0 if x is None else x for x in vals]+[float(x is None) for x in vals]


def forecast(r, history):
    # Only mature, earlier observations of other tokens. One example per mint.
    previous={a['mint']:a for a in history if a['ts']+900<r['ts'] and a['mint']!=r['mint']}
    if len(previous)<30:
        return None
    x=vector(r)
    near=sorted(previous.values(), key=lambda a:math.dist(x,vector(a)))[:20]
    return [sum(a['high']>=level for a in near)/len(near) for level in LEVELS]


def study(rows, ticks, now, since, preds):
    # preds caches forecasts by id: they use only windows finished before the entry.
    mature, scored, missing, waiting = [], [], 0, 0
    for r in rows:
        if r['ts']<since:
            continue
        series=ticks.get(r['id'], [])
        if r['id'] not in preds:
            preds[r['id']]=forecast(r,mature)
        pred=preds[r['id']]
        event=dict(r,pred=pred,high=None)
        scored.append(event)
        if now<r['ts']+900:
            waiting+=1
            continue
        times=[r['ts']]+[x[0] for x in series]+[r['ts']+900]
        if len(series)<15 or max(b-a for a,b in zip(times,times[1:]))>90:
            missing+=1
            continue
        event.update(high=100*(max(x[1] for x in series)/r['ref']-1),
                     fixed=simulate(r,series,False), trailing=simulate(r,series,True))
        mature.append(event)
    metrics=[]
    for i,lev in enumerate(LEVELS):
        valid=[x for x in mature if x['pred'] is not None]
        hits=sum(x['high']>=lev for x in valid)
        calls=[x for x in valid if x['pred'][i]>=.25]
        metrics.append([lev,sum(x['high']>=lev for x in mature),len(valid),hits,len(calls),sum(x['high']>=lev for x in calls)])
    return dict(n=len(mature),tokens=len(set(x['mint'] for x in mature)),waiting=waiting,missing=missing,
                fixed=sum(x['fixed'] for x in mature),trailing=sum(x['trailing'] for x in mature),
                metrics=metrics,recent=scored[-10:][::-1])


def poll(rows, now, store):
    import requests
    active=[r for r in rows if 0<=now-r['ts']<900 and re.fullmatch('[1-9A-HJ-NP-Za-km-z]{32,44}',r['pool'] or '')]
    pools=list(dict.fromkeys(r['pool'] for r in active))
    # Fill remaining slots only. PAPER positions always take priority.
    if len(pools)<30:
        try:
            rejected=read('ml_events.sqlite3',"""SELECT rejection_id AS id,mint,pool,
                detected_at AS ts, json_extract(metadata_json,'$.price') AS ref
                FROM rejections WHERE detected_at BETWEEN ? AND ?
                AND json_valid(metadata_json) AND json_extract(metadata_json,'$.price')>0
                ORDER BY detected_at LIMIT 100""",(now-300,now))
            for r in rejected:
                ref=num(r['ref'])
                if not ref or ref<=0 or not re.fullmatch('[1-9A-HJ-NP-Za-km-z]{32,44}',r['pool'] or ''):
                    continue
                if r['pool'] not in pools:
                    if len(pools)>=30:
                        continue
                    pools.append(r['pool'])
                active.append(dict(r,ref=ref,rejected=True))
        except (sqlite3.Error,ValueError):
            pass
    if not pools:
        return 0
    offset=(int(now/20)*30)%len(pools)
    selected=(pools[offset:]+pools[:offset])[:30]
    res=requests.get('https://api.dexscreener.com/latest/dex/pairs/solana/'+','.join(selected),timeout=6)
    if res.status_code==429:
        return 120
    res.raise_for_status()
    pairs={(p.get('pairAddress'),(p.get('baseToken') or {}).get('address')):p for p in (res.json().get('pairs') or []) if p.get('chainId')=='solana'}
    ts=time.time()
    with store:
        for r in active:
            p=pairs.get((r['pool'],r['mint']),{})
            price,liq=num(p.get('priceUsd')),num((p.get('liquidity') or {}).get('usd'))
            if r.get('rejected'):
                if price and price>0 and ts-r['ts']<=300:
                    store.execute('INSERT OR IGNORE INTO meme_ticks VALUES(?,?,?,?)',(r['id'],ts,price,liq))
                continue
            if price and 0<price<=50*r['ref'] and liq and liq>0 and ts-r['ts']<=900:
                store.execute('INSERT INTO ticks VALUES(?,?,?,?)',(r['id'],ts,price,liq))
    return 0


def rejection_worker(log):
    try:
        import rejection_ml
        rejection_ml.run(log, ROOT, DB/'ml_events.sqlite3')
    except Exception:
        log.exception('Could not start rejection ML')


def meme_worker(log):
    try:
        import meme_ml
        meme_ml.run(log, ROOT, DB/'ml_events.sqlite3')
    except Exception:
        log.exception('Could not start memecoin ML')


def run(log):
    import threading
    threading.Thread(target=paper_reaction.run, args=(log,ROOT,DB/'ml_events.sqlite3'),
                     name='paper-reaction',daemon=True).start()
    threading.Thread(target=rejection_worker, args=(log,), name='rejection-ml', daemon=True).start()
    filters=ROOT/'paper-filters-20261221.json'
    start=json.loads(filters.read_text())['start'] if filters.exists() else time.time()
    db=sqlite3.connect(ROOT/'strategy-lab.sqlite3')
    db.execute('CREATE TABLE IF NOT EXISTS ticks(id TEXT, ts REAL, price REAL, liq REAL, PRIMARY KEY(id,ts))')
    db.execute('CREATE TABLE IF NOT EXISTS epoch(start REAL PRIMARY KEY)')
    with db:
        if not db.execute('SELECT 1 FROM epoch').fetchone():
            db.execute('INSERT INTO epoch VALUES(?)',(time.time(),))
    db.execute('CREATE TABLE IF NOT EXISTS meme_ticks(id TEXT,ts REAL,price REAL,liq REAL,PRIMARY KEY(id,ts))')
    for worker in (lab_wallet_feed,lab_tournament):
        threading.Thread(target=worker.run,args=(log,ROOT,DB/'ml_events.sqlite3'),
                         name=worker.__name__,daemon=True).start()
    threading.Thread(target=meme_worker,args=(log,),name='memecoin-ml',daemon=True).start()
    epoch=db.execute('SELECT min(start) FROM epoch').fetchone()[0]
    preds={}
    journal=None
    retry=refresh=0
    while True:
        try:
            rows=entries(start)
            now=time.time()
            since=max(epoch,now-WEEK)
            if now>=retry:
                try:
                    retry=now+poll([r for r in rows if r['ts']>=since],now,db)
                except Exception:
                    retry=now+60
                    log.warning('PAPER lab price fetch failed')
            ticks=defaultdict(list)
            for k,ts,p,l in db.execute('SELECT * FROM ticks WHERE ts>=? ORDER BY id,ts',(since,)):
                ticks[k].append((ts,p,l))
            closed=sorted([r for r in rows if r['end'] and r['ret'] is not None],key=lambda r:r['end'])
            ranked=sorted(closed,key=lambda r:r['usd'], reverse=True)
            observed=read('ml_events.sqlite3',"""SELECT horizon_min h,count(*) n,
                sum(CASE WHEN outcome='OBSERVED' AND price_usd>0 AND json_extract(r.metadata_json,'$.price')>0
                THEN 1 ELSE 0 END) ok,
                sum(CASE WHEN outcome='OBSERVED' AND json_extract(r.metadata_json,'$.price')>0
                AND price_usd>=1.5*json_extract(r.metadata_json,'$.price') THEN 1 ELSE 0 END) up
                FROM observation_schedules o JOIN rejections r USING(rejection_id)
                WHERE o.created_at>=? AND o.status='done' GROUP BY horizon_min ORDER BY h""",(start,))
            payload=dict(start=start,since=since,updated=time.time(),n=len(closed),pending=len(rows)-len(closed),
                variants=variants(closed),groups=buckets(closed),best=ranked[:5],worst=ranked[::-1][:5],
                study=study(rows,ticks,time.time(),since,preds), observed=observed,backoff=retry>time.time())
            if now>=refresh:
                refresh=now+300
                try:
                    journal=lab_trades.report(DB/'trades.sqlite3',DB/'ml_events.sqlite3',
                                              ROOT/'dex_trails.jsonl',start,now)
                except Exception:
                    log.exception('PAPER trade journal report failed')
            payload['trades']=journal
            for key,filename in (('rejection_ml','rejection-ml'),('meme_ml','meme-ml'),
                                 ('reactions','paper-reactions'),('tournament','tournament'),
                                 ('wallet_feed','lab-wallets')):
                try:
                    payload[key] = json.loads((ROOT/(filename+'.json')).read_text())
                except (OSError,ValueError):
                    pass
            tmp=REPORT.with_suffix('.tmp')
            tmp.write_text(json.dumps(payload,allow_nan=False))
            tmp.replace(REPORT)
        except Exception:
            log.exception('PAPER lab report failed')
        time.sleep(20)
