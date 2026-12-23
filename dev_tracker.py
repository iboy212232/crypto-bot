"""Passive Solana PAPER monitor. No keys, no execution, no provider failover."""
import base64
import json
import re
import sqlite3
import struct
import time
from collections import defaultdict
from contextlib import closing

PUMP = '6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P'
TRADE = bytes([189,219,127,211,78,230,97,238])
ALPHABET = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
LIMITS = dict(connects=96, controls=12000, http=300, traffic=128_000_000)
MAX_WALLETS = 32
DDL = """
CREATE TABLE IF NOT EXISTS events(sig TEXT,idx INTEGER,mint TEXT,dev TEXT,seen REAL,
 kind TEXT,qty REAL,chain_ts REAL,PRIMARY KEY(sig,idx));
CREATE INDEX IF NOT EXISTS event_time ON events(seen);
CREATE INDEX IF NOT EXISTS by_mint ON events(mint,seen);
CREATE TABLE IF NOT EXISTS watches(dev TEXT,start REAL,end REAL,PRIMARY KEY(dev,start));
CREATE INDEX IF NOT EXISTS watch_time ON watches(end);
CREATE TABLE IF NOT EXISTS budget(day INTEGER,key TEXT,n INTEGER,PRIMARY KEY(day,key));
CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY,started REAL,pause REAL,status TEXT);
"""


def b58(data):
    n = int.from_bytes(data,'big')
    out = ''
    while n:
        n,i = divmod(n,58)
        out = ALPHABET[i]+out
    return '1'*(len(data)-len(data.lstrip(b'\0')))+out


def trades(value):
    # Only events inside the actual program frame, never arbitrary log messages.
    if value.get('err','missing') is not None:
        return
    stack = []
    for i,line in enumerate(value.get('logs') or []):
        if line.startswith('Program ') and not line.startswith('Program data: '):
            words=line.split()
            if len(words)>=3 and words[2]=='invoke':
                stack.append(words[1])
            elif len(words)>=3 and words[2] in ('success','failed:'):
                if not stack or stack.pop()!=words[1]:
                    return
            continue
        if not stack or stack[-1]!=PUMP or not line.startswith('Program data: '):
            continue
        try:
            raw=base64.b64decode(line[14:],validate=True)
        except ValueError:
            continue
        if len(raw)<97 or raw[:8]!=TRADE or raw[56] not in (0,1):
            continue
        qty=struct.unpack_from('<Q',raw,48)[0]/1e6
        when=struct.unpack_from('<q',raw,89)[0]
        if qty>0:
            yield i,b58(raw[8:40]),b58(raw[57:89]),'buy' if raw[56] else 'sell',qty,when


class Pause(Exception):
    pass


def usage(db):
    return dict(db.execute('SELECT key,n FROM budget WHERE day=?',(int(time.time()//86400),)))


def charge(db,key,n=1):
    day=int(time.time()//86400)
    with db:
        db.execute("""INSERT INTO budget VALUES(?,?,?) ON CONFLICT(day,key)
                      DO UPDATE SET n=n+excluded.n""",(day,key,n))
    if usage(db)[key]>LIMITS[key]:
        raise Pause('limit '+key)


def candidates(db,now):
    rows=db.execute("""SELECT p.mint,p.creator,p.ts,l.initial_buy,
        coalesce(f.ts,0) FROM (SELECT * FROM bot.pump_launches ORDER BY rowid DESC LIMIT 2000) p
        JOIN wallets.dev_launch l ON p.mint=l.mint
        LEFT JOIN lab.meme_wallet_predictions f ON f.kind='path' AND f.mint=p.mint
        WHERE p.ts>? AND l.initial_buy>0
        ORDER BY coalesce(f.ts,0)>? DESC,p.ts DESC""",(now-1800,now-300))
    group=defaultdict(dict)
    for mint,dev,ts,buy,pred in rows:
        if re.fullmatch('[1-9A-HJ-NP-Za-km-z]{32,44}',dev or ''):
            group[dev][mint]=ts
    return group


def transfer(tx,dev,mints):
    # Unclassified outflow only. Never turn a balance delta into a sale.
    if not tx or not tx.get('meta') or tx['meta'].get('err') is not None:
        return
    meta=tx['meta']
    if any(meta.get(k) is None for k in ('preTokenBalances','postTokenBalances')):
        return
    diff=defaultdict(float)
    for k,sign in [('preTokenBalances',1),('postTokenBalances',-1)]:
        for x in meta[k]:
            if x.get('owner')==dev and x.get('mint') in mints:
                a=x['uiTokenAmount']
                diff[x['mint']]+=sign*int(a['amount'])/10**a['decimals']
    for m,q in diff.items():
        if q>0:
            yield m,q


def record(db,v,dev,mints):
    sig=v['signature']
    for i,m,w,side,qty,ts in trades(v):
        if w==dev and m in mints and ts>=mints[m]-15:
            with db:
                db.execute('INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?,?,?)',
                           (sig,i,m,w,time.time(),side,qty,ts))


def check_outflow(db,v,dev,mints):
    import requests
    charge(db,'http')
    r=requests.post('https://api.mainnet-beta.solana.com',timeout=4,allow_redirects=False,
        json=dict(jsonrpc='2.0',id=1,method='getTransaction',params=[v['signature'],
        dict(commitment='confirmed',encoding='json',maxSupportedTransactionVersion=0)]))
    charge(db,'traffic',len(r.content))
    if r.status_code==429:
        raise Pause('429')
    r.raise_for_status()
    reply=r.json()
    if reply.get('error'):
        raise Pause('RPC error')
    tx=reply.get('result')
    for i,(m,q) in enumerate(transfer(tx,dev,mints)):
        with db:
            db.execute('INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?,?,?)',
                (v['signature'],-1-i,m,dev,time.time(),'outflow',q,tx.get('blockTime')))


def session(db):
    from websockets.sync.client import connect
    charge(db,'connects')
    subs={}
    pending=None
    refresh=send=write=0
    last_http=rotate=0
    groups={}
    with connect('wss://api.mainnet-beta.solana.com',open_timeout=6,close_timeout=2,
                 ping_interval=25,max_queue=16,max_size=262144) as ws:
        while True:
            now=time.time()
            if now>=refresh:
                groups=candidates(db,now)
                refresh=now+5
            if now>=write:
                with db:
                    db.executemany('UPDATE watches SET end=? WHERE dev=? AND start=?',
                                   [(now,w,t) for w,t in subs.values()])
                    db.execute('UPDATE state SET status=?',(json.dumps(dict(
                        active=len(subs),eligible=len(groups),updated=now,mode='online')),))
                write=now+5
            # Keep existing subscriptions within a small rotation buffer.
            ordered=list(groups)
            wanted=ordered[:10]
            wanted.extend(w for w,t in subs.values() if w in ordered[10:60])
            wanted.extend(w for w in ordered if w not in wanted)
            wanted=wanted[:MAX_WALLETS]
            if pending and now-pending[2]>15:
                raise TimeoutError()
            if not pending and now>=send:
                drop=next((k for k,(w,t) in subs.items() if w not in wanted),None)
                if drop is not None and subs[drop][0] in groups and now<rotate:
                    drop=None
                add=next((w for w in wanted if all(w!=x[0] for x in subs.values())),None)
                if drop is not None or (add and len(subs)<MAX_WALLETS):
                    if drop is not None:
                        rotate=now+18
                    method='logsUnsubscribe' if drop is not None else 'logsSubscribe'
                    params=[drop] if drop is not None else [dict(mentions=[add]),dict(commitment='confirmed')]
                    charge(db,'controls')
                    ws.send(json.dumps(dict(jsonrpc='2.0',id=1,method=method,params=params)))
                    pending=(drop,add,now)
                    send=now+1.1
            try:
                raw=ws.recv(timeout=.5,decode=False)
            except TimeoutError:
                continue
            charge(db,'traffic',len(raw))
            msg=json.loads(raw)
            if 'error' in msg:
                raise Pause('subscription error')
            if 'id' in msg and pending:
                drop,add,_=pending
                pending=None
                t=time.time()
                if drop is not None:
                    if msg.get('result') is not True:
                        raise Pause('unsubscribe')
                    w,start=subs.pop(drop)
                    with db:
                        db.execute('UPDATE watches SET end=? WHERE dev=? AND start=?',(t,w,start))
                else:
                    subs[msg['result']]=(add,t)
                    with db:
                        db.execute('INSERT INTO watches VALUES(?,?,?)',(add,t,t))
                continue
            p=msg.get('params',{})
            if p.get('subscription') not in subs:
                continue
            dev=subs[p['subscription']][0]
            mints=groups.get(dev,{})
            v=p['result']['value']
            if not mints or v.get('err') is not None:
                continue
            record(db,v,dev,mints)
            logs=v.get('logs') or []
            if (now-last_http>300 and usage(db).get('http',0)<LIMITS['http']
                and any('Instruction: Transfer' in l for l in logs)
                and not any(l.startswith('Program '+PUMP+' invoke') for l in logs)):
                last_http=time.time()
                check_outflow(db,v,dev,mints)


def run(log,root,path):
    with closing(sqlite3.connect(root/'dev-tracker.sqlite3',uri=True,timeout=5)) as db:
        db.executescript(DDL)
        with db:
            db.execute("INSERT OR IGNORE INTO state VALUES(1,?,0,'{}')",(time.time(),))
        for name,f in [('bot',path),('wallets',root/'lab-wallets.sqlite3'),('lab',root/'strategy-lab.sqlite3')]:
            while not f.exists():
                time.sleep(2)
            db.execute('ATTACH ? AS '+name,(f.as_uri()+'?mode=ro',))
        while True:
            until=db.execute('SELECT pause FROM state').fetchone()[0]
            time.sleep(max(0,until-time.time()))
            try:
                session(db)
            except Exception as exc:
                reason=str(exc) if isinstance(exc,Pause) else type(exc).__name__
                now=time.time()
                delay=900 if isinstance(exc,Pause) or '429' in str(exc) else 60
                if reason.startswith('limit '):
                    delay=(int(now//86400)+1)*86400-now+1
                with db:
                    db.execute('UPDATE state SET pause=?,status=?',(now+delay,json.dumps(
                        dict(mode=reason,updated=now,active=0))))
                log.warning('Dev PAPER monitor: %s',reason)
