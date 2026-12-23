"""Chronological PAPER tournament. No execution APIs or writes to trade stores."""
import json
import sqlite3
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from math import sqrt
from statistics import mean

from meme_ml import label
from meme_wallets import WalletIndex
from paper_reaction import WEEK, vector
from rejection_ml import number

STAKE, MIN_TOKENS = 10., 30
NAMES = ('Bot', 'Defender', 'Sniper', 'Exit', 'Hybrid')
SQL = """SELECT d.decision_id,d.mint,d.ts,d.strategy,d.features_json,a.entry_json,
        d.labelled_at,d.net_return_pct,a.exit_json FROM decisions d JOIN decision_audits a
        USING(decision_id) WHERE a.mode='PAPER' AND d.ts>=? ORDER BY d.ts,d.decision_id"""
DDL = """CREATE TABLE IF NOT EXISTS forecasts_v1(
 id TEXT PRIMARY KEY, entry REAL, predicted REAL, cutoff REAL, prediction TEXT)"""


def inputs(row, wallets, history):
    x=vector(row[:8],True)
    audit=json.loads(row[5])
    x['price']=number(audit.get('entry_reference_price')) or 0
    wallets.attach(row[1],row[2],x)
    # Only outcomes available at entry, even when replaying historical data.
    recent=[r[7] for r in history if r[6] and row[2]-3600<=r[6]<row[2]
            and number(r[7]) is not None]
    if len(recent)>=5:
        x['market_win']=mean(v>0 for v in recent)
        x['market_return']=mean(max(-100,min(v,100)) for v in recent)
    if x.get('buyers',0)>0 and 'buys' in x:
        x['buys_per_buyer']=x['buys']/x['buyers']
    if x.get('liquidity_usd',0)>0 and 'volume' in x:
        x['turnover']=x['volume']/x['liquidity_usd']
    x['unusual']=int(x.get('buys_per_buyer',0)>=5 and
                     (x.get('turnover',0)>=2 or x.get('pressure',0)>=.9))
    return x


def forest(xs,ys,weights):
    from sklearn.ensemble import ExtraTreesRegressor
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.pipeline import make_pipeline
    model=make_pipeline(DictVectorizer(sparse=False),ExtraTreesRegressor(
        n_estimators=64,min_samples_leaf=8,max_depth=8,random_state=42,n_jobs=1))
    return model.fit(xs,ys,extratreesregressor__sample_weight=weights)


def train(rows,ticks,wallets,cut):
    past=[r for r in rows if cut-WEEK<=r[2]<cut and r[6] and r[2]<=r[6]<cut
          and number(r[7]) is not None]
    counts=Counter(r[1] for r in past)
    if len(counts)<30:
        return None
    data=defaultdict(list)
    peaks=[]
    for r in past:
        x=inputs(r,wallets,past)
        weight=2**((r[2]-cut)/172800)/counts[r[1]]
        # All four outputs use the same [0,1] scale. Cap outliers for fitting only.
        y=[int(r[7]>0),int(r[7]<=-30),max(0,min(r[7],100))/100,max(0,min(-r[7],100))/100]
        for group in ('*',r[3]):
            data[group].append((x,y,weight,r[1]))
        if r[2]+300>=cut or x['price']<=0:
            continue
        seq=[(t-r[2],p,l) for t,p,l in ticks.get(r[0],()) if t<cut]
        path=label('path',seq,x['price'],x.get('liquidity_usd',0))
        if path:
            peaks.append((x,int(path[1][1]),weight))
    models={}
    for group,items in data.items():
        xs,ys,ws,mints=zip(*items)
        if group=='*' or (len(items)>=100 and len(set(mints))>=30 and sum(y[0] for y in ys)>=10):
            models[group]=forest(xs,ys,ws)
    # Never substitute a final trade return for the price path.
    peak=forest(*zip(*peaks)) if len(peaks)>=30 and sum(y for _,y,_ in peaks)>=3 else None
    return cut,models,peak,len(past),len(peaks)


def forecast(bundle,rows,wallets,history):
    cut,models,peak,_,_=bundle
    if not rows or peak is None:
        return {}
    xs=[inputs(r,wallets,history) for r in rows]
    spikes=peak.predict(xs)
    groups=defaultdict(list)
    for i,r in enumerate(rows):
        if r[2]>=cut:
            groups[r[3] if r[3] in models else '*'].append(i)
    out={}
    for key,ids in groups.items():
        for i,p in zip(ids,models[key].predict([xs[j] for j in ids])):
            win,risk,up,down=map(float,p)
            x=xs[i]
            out[rows[i][0]]=dict(win=win,risk=risk,peak=float(spikes[i]),
                gain=100*up/win if win>0 else None,loss=100*down/(1-win) if win<1 else None,
                ev=100*(up-down),unusual=x['unusual'],market=x.get('market_win'),
                wallets=any(k.startswith('w_') for k in x),special=key!='*')
    return out


def allowed(p):
    defend=p['win']>=.10
    spike=p['peak']>=.25
    return [True,defend,spike,True,defend and spike and not p['unusual'] and
            p['risk']<.25 and p['ev']>0]


def pnl(ref,depth,price,liq,collapse):
    units=STAKE*.995/(ref*(1.01+2*STAKE/depth))
    gross=units*price
    return gross*(1-min(.99,.01+2*gross/max(1,liq)))*.995*(.5 if collapse else 1)-STAKE


def outcomes(r,p,ticks,stamp):
    a,b=json.loads(r[5]),json.loads(r[8] or '{}')
    ref,depth=number(a.get('entry_reference_price')),number(a.get('liquidity_usd'))
    price,liq=number(b.get('observed_exit_price')),number(b.get('liquidity_used_usd'))
    if any(v is None or v<=0 for v in (ref,depth,price,liq)):
        return None
    base=(r[6],pnl(ref,depth,price,liq,b.get('exit_reason')=='liq-collapse'))
    # Alternative exits can only shorten the bot's holding period.
    # A trigger fills on the next available tick, otherwise the original exit wins.
    high=ref
    trigger=False
    target=.20 if p['peak']<.25 else .45
    stop=.06 if p['risk']>=.25 else .10
    for t,v,l in ticks:
        if not stamp<t<r[6] or not l or l<=0 or v<=0:
            continue
        if trigger:
            return base,(t,pnl(ref,depth,v,l,l<depth*.5))
        high=max(high,v)
        trigger=(v>=ref*(1+target) or v<=ref*(1-stop) or l<.5*depth or
                 (high>=1.15*ref and v<=high*(.94 if p['risk']>=.25 else .90)))
    return base,base


def thin(curve,size=400):
    """Evenly spaced chart points, first and last always kept."""
    if len(curve)<=size:
        return curve
    return [curve[i*(len(curve)-1)//(size-1)] for i in range(size)]


def margin(groups):
    """Half of the 95% range of the mean. Clustered: entries of one token are correlated."""
    if len(groups)<MIN_TOKENS:
        return None
    n=sum(map(len,groups.values()))
    avg=sum(map(sum,groups.values()))/n
    return 1.96*sqrt(sum(sum(v-avg for v in vs)**2 for vs in groups.values()))/n


def portfolio(opportunities,idx):
    # Fixed stake on every accepted entry. A cash limit would end the comparison at ruin.
    net=high=dd=missed=0.
    opened=[]
    curve=[0.]
    wins=trades=early=0
    results=defaultdict(list)
    for ts,flags,base,alt,mint in opportunities+[(float('inf'),None,None,None,None)]:
        while opened and opened[0][0]<=ts:
            _,profit=opened.pop(0)
            net+=profit
            wins+=profit>0
            trades+=1
            high=max(high,net)
            dd=max(dd,high-net)
        if flags is None:
            break
        if flags[idx]:
            chosen=alt if idx in (3,4) else base
            early+=chosen[0]<base[0]
            opened.append(chosen)
            opened.sort()
            results[mint].append(chosen[1])
        else:
            missed+=max(0,base[1])
        curve.append(round(net,2))
    curve.append(round(net,2))
    avg=net/trades if trades else None
    half=margin(results)
    ci=None if half is None else [round(avg-half,3),round(avg+half,3)]
    return dict(name=NAMES[idx],n=trades,tokens=len(results),wins=wins,early=early,
                avg=round(avg,3) if trades else None,ci=ci,
                missed=round(missed,2),net=round(net,2),dd=round(dd,2),curve=thin(curve))


def replay(rows,preds,ticks):
    usable=[]
    missing=pending=0
    for r in rows:
        rec=preds.get(r[0])
        if not r[6]:
            pending+=1
            continue
        if not rec or not r[2]<=rec[0]<r[6]:
            missing+=1
            continue
        stamp,p=rec
        exits=outcomes(r,p,ticks.get(r[0],()),stamp)
        if not exits:
            missing+=1
            continue
        usable.append((r[2],allowed(p),*exits,r[1]))
    return dict(n=len(usable),missing=missing,pending=pending,
                models=[portfolio(usable,i) for i in range(5)])


def read_ticks(store):
    ticks=defaultdict(list)
    for rid,t,p,l in store.execute('SELECT id,ts,price,liq FROM ticks ORDER BY ts'):
        ticks[rid].append((t,p,l))
    return ticks


def refit(rows,ticks,wallets,now):
    trained=train(rows,ticks,wallets,now)
    closed=[r for r in rows if r[6] and r[6]<now]
    back=None
    if len(closed)>=100:
        covered=[r for r in closed if ticks.get(r[0])]
        if len(covered)<40:
            return trained,None
        cut=covered[int(.8*len(covered))][2]
        test=[r for r in closed if r[2]>=cut]
        bundle=train(rows,ticks,wallets,test[0][2])
        if bundle and bundle[2] is not None:
            old=forecast(bundle,test,wallets,rows)
            back=replay(test,{r[0]:(r[2],old[r[0]]) for r in test},ticks)
    return trained,back


def cycle(db,store,bundle,wallets,now,root):
    # Score each entry at most once. Repeated mints are separate opportunities.
    fresh=[r for r in db.execute(SQL,(max(now-20,bundle[0]),)) if r[6] is None and
           not store.execute('SELECT 1 FROM forecasts_v1 WHERE id=?',(r[0],)).fetchone()]
    if not fresh:
        return
    wallets.refresh_lab(root)
    # Same window as training: inputs() needs closes from the last hour, whenever they opened.
    preds=forecast(bundle,fresh,wallets,db.execute(SQL,(now-WEEK,)).fetchall())
    with store:
        for r in fresh:
            if r[0] in preds:
                store.execute('INSERT OR IGNORE INTO forecasts_v1 VALUES(?,?,?,?,?)',
                              (r[0],r[2],time.time(),bundle[0],json.dumps(preds[r[0]],allow_nan=False)))


def run(log,root,path):
    with ThreadPoolExecutor(max_workers=1) as pool, closing(
            sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db, closing(
            sqlite3.connect(root/'strategy-lab.sqlite3')) as store:
        store.execute(DDL)
        store.execute('CREATE TABLE IF NOT EXISTS tournament_epoch_v1(id INTEGER PRIMARY KEY,ts REAL)')
        wallets=WalletIndex()
        refresh=write=0
        bundle=future=back=None
        while True:
            try:
                now=time.time()
                if future and future.done():
                    job,future=future,None
                    new,history=job.result()
                    if new and new[2] is not None:
                        bundle,back=new,history
                        with store:
                            store.execute('INSERT OR IGNORE INTO tournament_epoch_v1 VALUES(1,?)',(time.time(),))
                if now>=refresh and future is None:
                    wallets.refresh(db)
                    wallets.refresh_lab(root)
                    rows=db.execute(SQL,(now-WEEK,)).fetchall()
                    future=pool.submit(refit,rows,read_ticks(store),wallets,now)
                    refresh=time.time()+300
                if bundle:
                    cycle(db,store,bundle,wallets,now,root)
                if now>=write:
                    report=dict(updated=now,start=None,back=back,live=None)
                    if bundle:
                        start=store.execute('SELECT ts FROM tournament_epoch_v1 WHERE id=1').fetchone()[0]
                        rows=db.execute(SQL,(start,)).fetchall()
                        preds={i:(ts,json.loads(raw)) for i,ts,raw in store.execute(
                            'SELECT id,predicted,prediction FROM forecasts_v1')}
                        report.update(start=start,train=bundle[3],paths=bundle[4],
                                      arms=sorted(set(bundle[1])-{'*'}),saved=len(preds),
                                      live=replay(rows,preds,read_ticks(store)),
                                      recent=[dict(ts=r[2],arm=r[3],**preds[r[0]][1]) for r in
                                              reversed(rows) if r[0] in preds][:6])
                    tmp=root/'tournament.tmp'
                    tmp.write_text(json.dumps(report,allow_nan=False))
                    tmp.replace(root/'tournament.json')
                    write=now+10
            except Exception:
                log.exception('PAPER tournament failed')
                time.sleep(10)
            time.sleep(.5)
