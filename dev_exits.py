"""Forward PAPER exits. Rebuild only from observations saved before each decision."""
import json
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from dev_tracker import usage, LIMITS


def signals(events,start,now,initial,price_ratio,launch,prior=0):
    seen=[e for e in events if e[0]<now and e[0]>=start]
    sells=[(t,q) for t,k,q in seen if k=='sell']
    volume=sum(q for t,q in sells)
    first=sells[0][0] if sells else None
    return [min(3,volume/initial),len(sells),
            min(3,sum(q for t,q in sells if t>=now-60)/initial),
            min(1800,first-launch)/1800 if first else 1,
            int(any(k=='buy' and first and t>first for t,k,q in seen)),
            int(any(k=='outflow' for t,k,q in seen)),
            min(3,price_ratio),min(1,(now-start)/300),min(10,prior)]


def train(history):
    from sklearn.linear_model import LogisticRegression
    y=[label for x,label in history]
    if len(y)<40 or min(sum(y),len(y)-sum(y))<5 or sum(x[1]>0 for x,_ in history)<5:
        return None
    return LogisticRegression(max_iter=300).fit([x for x,_ in history],y)


def cutoffs(seq,events,initial,launch,watches,prior=0):
    start,entry,depth=seq[0]
    normal=len(seq)-1
    for i,(_,p,l) in enumerate(seq[1:-1],1):
        if p>=1.5*entry or p<=.7*entry or l<=.5*depth:
            normal=i+1
            break
    guard=quarter=normal
    sold=0
    for t,k,q in events:
        if k!='sell' or t<start:
            continue
        sold+=q
        idx=next((i for i,(ts,_,_) in enumerate(seq) if ts>t),normal)
        guard=min(guard,idx)
        if sold>=.25*initial:
            quarter=min(quarter,idx)
    # One learning example per token. Act on the next quote after the decision.
    example=None
    for i,(ts,p,l) in enumerate(seq[1:-2],1):
        if i>=normal-1:
            break
        if not any(a<=ts<=b for a,b in watches):
            continue
        x=signals(events,start,ts,initial,p/entry,launch,prior)
        if x[1] or ts-start>=60:
            outcome=int(any(v<=.85*p or liq<=.5*l for _,v,liq in seq[i+1:]))
            example=(i,x,outcome)
            break
    return normal,guard,quarter,example


def pnl(seq,index):
    _,entry,depth=seq[0]
    _,price,liq=seq[index]
    gross=9.95*price/(entry*(1.01+20/depth))
    return gross*.995*max(0.,.99-2*gross/liq)-10


def summary(name,values):
    cash=peak=dd=0
    for v,early in values:
        cash+=v
        peak=max(peak,cash)
        dd=max(dd,peak-cash)
    return dict(name=name,n=len(values),early=sum(e for v,e in values),
                wins=sum(v>0 for v,e in values),usd=round(cash,2),dd=round(dd,2))


def compare(rows,paths,known,initials,events,watches):
    results=[[] for _ in range(4)]
    history=[]
    pending=[]
    model=None
    fitted=-1
    free=covered=scored=0
    sold_before=defaultdict(list)
    for (m,w),evs in events.items():
        first=next((ts for ts,k,q in evs if k=="sell"),None)
        if first:
            sold_before[w].append((m,first))
    for row,pred,mint in sorted(rows,key=lambda a:a[0][0]):
        t,end,rid,_,_,net=row
        seq=paths.get(rid,[])
        launch,dev=known.get(mint,(0,None))
        init_ts,buy,_=initials.get(mint,(0,0,None))
        example=None
        ml=None
        tracked=False
        if seq and buy and init_ts<t and launch<t and dev:
            spans=watches.get(dev,[])
            tracked=any(a<seq[-1][0] and b>=seq[0][0] for a,b in spans)
            ev=events.get((mint,dev),[])
            prior=sum(other!=mint and ts<t for other,ts in sold_before[dev])
            normal,guard,quarter,example=cutoffs(seq,ev,buy,launch,spans,prior)
            ml=normal
        if example:
            i,x,outcome=example
            # Only use examples that finished before this token's observation began.
            while pending and pending[0][0]<t:
                history.append(pending.pop(0)[1])
            if fitted!=len(history):
                model=train(history)
                fitted=len(history)
            if model is not None and model.predict_proba([x])[0,1]>=.6:
                ml=min(normal,i+1)
            pending.append((end,(x,outcome)))
        if t<free or pred[1]<.25 or pred[-1]>=.25 or net is None:
            continue
        free=end
        covered+=tracked
        scored+=int(bool(example and model is not None))
        results[0].append((net,False))
        for values,index in zip(results[1:],(guard,quarter,ml) if tracked else (None,)*3):
            early=index is not None and index<normal
            values.append((pnl(seq,index) if early else net,early))
    all_rows=history+[x for _,x in pending]
    return dict(assessed=len(rows),covered=covered,examples=len(all_rows),scored=scored,
                examples_sell=sum(x[1]>0 for x,_ in all_rows),ready=train(all_rows) is not None,
                variants=[summary(n,v) for n,v in zip(('Database 25%','Dev Guard','Dev Guard 25','Dev ML'),results)])


def report(root,store,data,paths,wallets,started):
    with closing(sqlite3.connect((root/'dev-tracker.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
        events=defaultdict(list)
        watches=defaultdict(list)
        for m,w,t,k,q in db.execute('SELECT mint,dev,seen,kind,qty FROM events WHERE seen>=? ORDER BY seen',(started-1800,)):
            events[m,w].append((t,k,q))
        for w,a,b in db.execute('SELECT dev,start,end FROM watches WHERE end>=?',(started,)):
            watches[w].append((a,b))
    rows=[]
    for m,rid,ts,raw in store.execute("SELECT mint,id,ts,p FROM meme_wallet_predictions WHERE kind='path' AND ts>=?",(started,)):
        r=data.get(m)
        if r and r[2]==rid and started<=r[0]<=ts<r[0]+15:
            rows.append((r,json.loads(raw),m))
    return dict(started=started,**compare(rows,paths,wallets.creator,wallets.initial,events,watches))


def status(root):
    with closing(sqlite3.connect((root/'dev-tracker.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
        pause,raw=db.execute('SELECT pause,status FROM state').fetchone()
        counts=dict(db.execute('SELECT kind,count(*) FROM events WHERE seen>? GROUP BY kind',(time.time()-3600,)))
        return dict(json.loads(raw),pause=pause,counts=counts,usage=usage(db),limits=LIMITS)
