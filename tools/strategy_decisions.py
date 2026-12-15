import json,random,statistics as st,datetime,collections,sys
rows=[]
for l in open(sys.argv[1]+'/ml_decisions.jsonl',encoding='utf-8'):
    r=json.loads(l)
    if r['net_return_pct'] is None: continue
    f=json.loads(r['features_json']); a=json.loads(r['entry_json']) if r['entry_json'] else {}
    rows.append(dict(ts=r['ts'],mint=r['mint'],arm=r['strategy'],pnl=r['net_return_pct'],reason=r['exit_reason'],liq=f.get('liquidity_usd'),age=f.get('token_age_min'),m5=f.get('change_m5_pct'),h1=f.get('change_h1_pct'),bs=f.get('buy_sell_ratio'),hold=f.get('holder_count'),src=f.get('source'),pump=r['mint'].endswith('pump'),size=a.get('position_usd')))
if not rows:
    print("Brak rozliczonych decyzji.")
    sys.exit(0)
rows.sort(key=lambda r:r['ts']); print(len(rows), datetime.datetime.fromtimestamp(rows[0]['ts']).date(), datetime.datetime.fromtimestamp(rows[-1]['ts']).date())
def ci(rs,it=1500):
    g=collections.defaultdict(list)
    for r in rs:g[r['mint']].append(r['pnl'])
    ks=list(g);
    if len(ks)<8:return (float('nan'),)*2
    rnd=random.Random(1);m=[]
    for _ in range(it):
        s=c=0
        for _ in ks:
            v=g[rnd.choice(ks)];s+=sum(v);c+=len(v)
        m.append(s/c)
    m.sort();return m[int(.025*it)],m[int(.975*it)]
def ln(n,rs):
    if not rs:print(n,'N=0');return
    lo,hi=ci(rs);w=sum(r['pnl']>0 for r in rs)/len(rs)
    print(f"{n:26s} N={len(rs):4d} mint={len({r['mint'] for r in rs}):4d} śr%={st.mean(r['pnl'] for r in rs):+6.2f} [{lo:+5.1f};{hi:+5.1f}] win={w*100:4.1f}% collapse={sum(r['reason']=='liq-collapse' for r in rs)/len(rs)*100:4.1f}%")
cut=int(len(rows)*.6)
for nm,d in (('ALL',rows),('TRAIN',rows[:cut]),('TEST',rows[cut:])):
    print('==',nm)
    ln('wszystko',d)
    for lo,hi in ((0,5e3),(5e3,10e3),(10e3,20e3),(20e3,30e3),(30e3,60e3),(60e3,1e12)):
        ln(f'liq {lo/1e3:.0f}-{hi/1e3:.0f}k',[r for r in d if r['liq'] is not None and lo<=r['liq']<hi])
    ln('pump',[r for r in d if r['pump']]);ln('nonpump',[r for r in d if not r['pump']])
    ln('liq>=30k pump',[r for r in d if r['pump'] and (r['liq'] or 0)>=30e3]);ln('liq>=30k nonpump',[r for r in d if not r['pump'] and (r['liq'] or 0)>=30e3])
    ln('liq>=15k',[r for r in d if (r['liq'] or 0)>=15e3])
    ln('liq>=15k pump',[r for r in d if r['pump'] and (r['liq'] or 0)>=15e3])
print('== cechy (ALL, liq>=10k)')
d=[r for r in rows if (r['liq'] or 0)>=10e3]
for nm,f in (('holders<300',lambda r:r['hold'] is not None and r['hold']<300),('holders 300-1000',lambda r:r['hold'] is not None and 300<=r['hold']<1000),('holders>=1000',lambda r:r['hold'] is not None and r['hold']>=1000),('holders brak',lambda r:r['hold'] is None),('age<10',lambda r:r['age'] is not None and r['age']<10),('age10-60',lambda r:r['age'] is not None and 10<=r['age']<60),('age>=60',lambda r:r['age'] is not None and r['age']>=60),('b/s<1.5',lambda r:(r['bs'] or 0)<1.5),('b/s 1.5-3',lambda r:1.5<=(r['bs'] or 0)<3),('b/s>=3',lambda r:(r['bs'] or 0)>=3)):
    ln(nm,[r for r in d if f(r)])
for a in ('momentum_fast','momentum_slow','dip_after_pump','buy_flow'): ln(a+' liq>=10k',[r for r in d if r['arm']==a])
