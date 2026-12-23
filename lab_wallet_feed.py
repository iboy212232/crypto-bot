"""Read-only PAPER telemetry. No keys, RPC retries or copy-trading actions."""
import json
import queue
import re
import sqlite3
import time
from contextlib import closing

from meme_wallets import snapshot

INBOX = queue.Queue(maxsize=2000)
LAUNCHES = queue.Queue(maxsize=2000)
active = False
cooldown = {}
DDL = """
CREATE TABLE IF NOT EXISTS dev_launch(
 mint TEXT PRIMARY KEY, seen REAL, initial_buy REAL, sol_amount REAL);
CREATE INDEX IF NOT EXISTS dev_seen ON dev_launch(seen);
CREATE TABLE IF NOT EXISTS deltas(
 signature TEXT, mint TEXT, wallet TEXT, observed REAL, saved REAL, amount REAL,
 UNIQUE(signature,mint,wallet));
CREATE TABLE IF NOT EXISTS ownership(mint TEXT, seen REAL, features TEXT, PRIMARY KEY(mint,seen));
CREATE INDEX IF NOT EXISTS by_seen ON ownership(seen);
CREATE INDEX IF NOT EXISTS by_saved ON deltas(saved);
"""


def receive(tx, watched):
    import helius_webhook
    sig=helius_webhook.signature(tx)
    if not sig:
        return
    for before,after in helius_webhook.snapshots(tx,watched):
        def balances(row):
            return {h['mint']:float(h['ui_amount']) for h in row['holdings']}
        a,b=balances(before),balances(after)
        for mint in a.keys() | b.keys():
            delta=b.get(mint,0)-a.get(mint,0)
            if delta:
                INBOX.put_nowait((sig,mint,after['address'],after['timestamp'],delta))


def launch(message):
    if not active or message.get('txType') != 'create':
        return
    from meme_wallets import numeric
    amount = numeric(message.get('initialBuy'))
    sol = numeric(message.get('solAmount'))
    if amount is not None and amount >= 0:
        LAUNCHES.put_nowait((message['mint'], time.time(), amount,
                              sol if sol is not None and sol >= 0 else None))


def drain(store):
    with store:
        for _ in range(500):
            try:
                row = LAUNCHES.get_nowait()
            except queue.Empty:
                break
            store.execute('INSERT OR IGNORE INTO dev_launch VALUES(?,?,?,?)',row)
    with store:
        for _ in range(500):
            try:
                sig,m,w,ts,delta=INBOX.get_nowait()
            except queue.Empty:
                break
            store.execute('INSERT OR IGNORE INTO deltas VALUES(?,?,?,?,?,?)',
                          (sig,m,w,ts,time.time(),delta))


def choose(db, samples, now):
    for m in list(cooldown):
        if cooldown[m] <= now:
            del cooldown[m]
    # One follow-up per mint, then rotate even when reports are incomplete.
    due=[(ts,m) for m,(ts,_) in samples.items() if 60<=now-ts<=300]
    if due:
        return min(due)[1]
    sql="""SELECT mint,max(ts) AS last FROM scan_events
        WHERE ts>? AND stage IN ('entered','shortlisted','evaluated','rejected') AND price>0 AND liq_usd>0
        GROUP BY mint ORDER BY max(stage='entered') DESC,max(stage='shortlisted') DESC,last DESC LIMIT 100"""
    for (mint,_) in db.execute(sql,(now-240,)):
        if mint not in cooldown and mint not in samples and re.fullmatch('[1-9A-HJ-NP-Za-km-z]{32,44}',mint or ''):
            return mint


def collect(db,store,samples):
    import requests
    now=time.time()
    for m in list(samples):
        if now-samples[m][0]>300:
            del samples[m]
    mint=choose(db,samples,now)
    if not mint:
        return 30,'idle'
    previous = samples.pop(mint,None)
    cooldown[mint] = now+900
    resp=requests.get('https://api.rugcheck.xyz/v1/tokens/'+mint+'/report',
                      timeout=5,allow_redirects=False)
    if resp.status_code==429:
        delay=resp.headers.get('Retry-After','')
        return max(300,int(delay) if delay.isdigit() else 300),'limit'
    if resp.status_code!=200:
        return 90,'unavailable'
    body=resp.json()
    if not isinstance(body,dict) or body.get('mint',mint)!=mint:
        return 60,'missing'
    ts=time.time()
    if not body.get('creator'):
        row=db.execute('SELECT creator FROM pump_launches WHERE mint=? AND ts<?',(mint,ts)).fetchone()
        if row:
            body['creator']=row[0]
    attrs,sample=snapshot(body,previous,ts)
    if not attrs:
        return 30,'missing'
    if previous is None:
        samples[mint]=sample
    with store:
        store.execute('INSERT INTO ownership VALUES(?,?,?)',(mint,ts,json.dumps(attrs,allow_nan=False)))
    return 30,'ok'


def status(store,state):
    now=time.time()
    n,last=store.execute('SELECT count(*),max(saved) FROM deltas WHERE saved>?',(now-3600,)).fetchone()
    count,tokens,seen,paired,moved=store.execute("""SELECT count(*),count(distinct mint),max(seen),
        count(json_extract(features,'$.w_large_up_pp')),
        sum(coalesce(json_extract(features,'$.w_large_up_pp'),0)+
            coalesce(json_extract(features,'$.w_large_down_pp'),0)>0)
        FROM ownership WHERE seen>?""",(now-3600,)).fetchone()
    launches,positive=store.execute("SELECT count(*),sum(initial_buy>0) FROM dev_launch WHERE seen>?",(now-3600,)).fetchone()
    return dict(updated=now,state=state,launches=launches,positive=positive or 0,flows=n,last=last,samples=count,tokens=tokens,
                seen=seen,paired=paired,moved=moved or 0)


def run(log,root,path):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db, closing(
            sqlite3.connect(root/'lab-wallets.sqlite3')) as store:
        global active
        store.executescript(DDL)
        active = True
        samples={}
        due=write=0
        state='idle'
        while True:
            try:
                drain(store)
                if time.time()>=due:
                    try:
                        delay,state=collect(db,store,samples)
                    except Exception as exc:
                        log.warning('Lab ownership unavailable: %s',type(exc).__name__)
                        delay,state=90,'unavailable'
                    due=time.time()+delay
                if time.time()>=write:
                    tmp=root/'lab-wallets.tmp'
                    tmp.write_text(json.dumps(status(store,state)))
                    tmp.replace(root/'lab-wallets.json')
                    write=time.time()+15
            except Exception:
                log.exception('Lab wallet feed failed')
                time.sleep(10)
            time.sleep(1)
