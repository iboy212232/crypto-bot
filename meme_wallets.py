"""Point-in-time wallet attributes for PAPER research. Never pass addresses to ML."""
import json
from bisect import bisect_left, insort
from collections import defaultdict
from math import isfinite

WINDOW = 300
LARGE_USD = 1000


def numeric(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value):
        return value


def ownership(report):
    """Only explicit ownership percentages. Unknown holders need not have sold."""
    if not isinstance(report, dict):
        return {}
    holders = report.get('topHolders')
    if not isinstance(holders, list):
        return {}
    pools = {m.get('pubkey') for m in report.get('markets') or [] if isinstance(m,dict)}
    vaults = {m.get(k) for m in report.get('markets') or [] if isinstance(m,dict)
              for k in ('liquidityA','liquidityB') if isinstance(m.get(k),str)}
    owners = defaultdict(float)
    for h in holders:
        if not isinstance(h, dict) or h.get("address") in vaults:
            continue
        owner, pct = h.get('owner'), numeric(h.get('pct'))
        if isinstance(owner,str) and owner and owner not in pools and pct and 0<pct<=100:
            owners[owner] += pct
    if not owners or sum(owners.values()) > 100.01:
        return {}
    return dict(owners)


def snapshot(report, previous, now):
    owners = ownership(report)
    creator = report.get('creator') if isinstance(report,dict) else None
    attrs = {}
    if owners:
        if creator in owners:
            attrs['w_dev_pct'] = owners[creator]
        others = [pct for addr,pct in owners.items() if addr!=creator]
        if others:
            attrs['w_top_pct'] = max(others)
            attrs['w_large_pct'] = sum(p for p in others if p>=1)
        if previous and 0 < now-previous[0] <= 7200:
            old = previous[1]
            if creator in old and creator in owners:
                attrs['w_dev_delta_pp'] = owners[creator]-old[creator]
            changes = [owners[a]-old[a] for a in old.keys() & owners.keys()
                       if a!=creator and old[a]>=1]
            if changes:
                attrs['w_large_up_pp'] = sum(max(0,d) for d in changes)
                attrs['w_large_down_pp'] = sum(max(0,-d) for d in changes)
    return attrs, (now,owners)


class WalletIndex:
    """Load once, then read appended rows only. Missing coverage remains unknown."""
    def __init__(self):
        self.cursor = defaultdict(int)
        self.creator = {}
        self.launches = defaultdict(list)
        self.flows = defaultdict(list)
        self.latest_flow = 0
        self.samples = defaultdict(list)
        self.initial = {}

    def refresh_lab(self, root):
        from contextlib import closing
        import sqlite3
        path = root/'lab-wallets.sqlite3'
        if not path.exists():
            return
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='ownership'").fetchone():
                return
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='dev_launch'").fetchone():
                for i,m,t,buy,sol in db.execute("SELECT rowid,* FROM dev_launch WHERE rowid>? ORDER BY rowid",
                                                (self.cursor['dev_launch'],)):
                    self.initial[m] = (t,buy,sol)
                    self.cursor['dev_launch']=i
            for i,m,t,raw in db.execute('SELECT rowid,* FROM ownership WHERE rowid>? ORDER BY rowid',
                                        (self.cursor['ownership'],)):
                self.samples[m].append((t,json.loads(raw)))
                self.cursor['ownership']=i
            for i,m,w,t,s,v in db.execute('SELECT rowid,mint,wallet,observed,saved,amount FROM deltas WHERE rowid>? ORDER BY rowid',
                                          (self.cursor['deltas'],)):
                self.flows[m].append((s,t,w,'buy' if v>0 else 'sell',abs(v)))
                self.latest_flow=max(self.latest_flow,s)
                self.cursor['deltas']=i

    def refresh(self, db):
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        def appended(table, cols):
            if table not in tables:
                return
            sql = f'SELECT rowid,{cols} FROM {table} WHERE rowid>? ORDER BY rowid'
            for rid,*row in db.execute(sql,(self.cursor[table],)):
                yield row
                self.cursor[table] = rid

        for mint,addr,ts in appended('pump_launches','mint,creator,ts'):
            if mint and addr and numeric(ts):
                self.creator[mint] = (ts,addr)
                insort(self.launches[addr],ts)
        for mint,ts,raw in appended('token_intel','mint,ts,intel_json'):
            try:
                addr = json.loads(raw).get('creator')
            except (TypeError,ValueError,AttributeError):
                continue
            if addr and mint and numeric(ts) and ts < self.creator.get(mint,(float('inf'),))[0]:
                self.creator[mint] = (ts,addr)
        for mint,addr,ts,observed,action,amount,quality in appended(
                'copy_signals','token,address,ts,observed_at,action,token_amount,data_quality'):
            if not mint or not addr or action not in ('buy','sell') or not numeric(ts):
                continue
            if (quality or '').lower()!='ok' or not numeric(observed):
                continue
            self.latest_flow = max(self.latest_flow,ts,observed)
            self.flows[mint].append((ts,observed,addr,action,numeric(amount)))

    def attach(self, mint, ts, x):
        for seen,values in reversed(self.samples.get(mint,())):
            if seen < ts:
                if ts-seen<=WINDOW:
                    x.update(values)
                break
        known,addr = self.creator.get(mint,(None,None))
        if known is not None and known < ts:
            launches = self.launches.get(addr,())
            n = bisect_left(launches,known)
            x['w_dev_known'] = 1
            first = self.initial.get(mint)
            if first and known <= first[0] < ts:
                x['w_dev_initial_buy'] = first[1]
                if first[2] is not None:
                    x['w_dev_initial_sol'] = first[2]
            if n:
                x['w_dev_prior'] = n
                x['w_dev_24h'] = n-bisect_left(launches,known-86400)
                x['w_dev_gap_min'] = (known-launches[n-1])/60
        else:
            addr = None
        for saved,observed,wallet,side,amount in self.flows.get(mint,()):
            if not ts-WINDOW <= observed < ts or saved >= ts:
                continue
            direction = 'in' if side=='buy' else 'out'
            key = 'w_tracked_'+direction
            x[key] = x.get(key,0)+1
            if addr==wallet:
                x['w_dev_'+direction] = 1
            elif amount and amount>0 and amount*x['price']>=LARGE_USD:
                key = 'w_large_'+direction
                x[key] = x.get(key,0)+1


def coverage(rows):
    xs = [r[3] for r in rows]
    def count(*keys):
        return sum(any(k in x for k in keys) for x in xs)
    return dict(n=len(xs), initial=count('w_dev_initial_buy'), creator=count('w_dev_known','w_dev_pct'), repeat=count('w_dev_prior'),
                developer_flow=sum(any(x.get(k,0) for k in ('w_dev_in','w_dev_out','w_dev_delta_pp')) for x in xs),
                tracked=count('w_tracked_in','w_tracked_out'),
                large=sum(any(x.get(k,0) for k in ('w_large_in','w_large_out','w_large_up_pp','w_large_down_pp')) for x in xs),
                holdings=count('w_top_pct'), any=sum(any(k.startswith('w_') for k in x) for x in xs))
