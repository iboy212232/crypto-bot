import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

import lab_tournament as cup
import lab_wallet_feed as feed
from meme_wallets import WalletIndex, snapshot


def decision(i=1,t=10,end=100):
    entry={'entry_reference_price':1,'liquidity_usd':10000}
    close={'observed_exit_price':.9,'liquidity_used_usd':10000}
    return (i,'mint',t,'fast','{}',json.dumps(entry),end,-15,json.dumps(close))


P=dict(win=.2,peak=.3,ev=3,risk=.15,unusual=0)


class Competition(unittest.TestCase):
    def test_defender_and_hybrid(self):
        self.assertEqual(cup.allowed(P),[True]*5)
        self.assertEqual(cup.allowed(dict(P,win=.09)),[True,False,True,True,False])
        self.assertEqual(cup.allowed(dict(P,peak=.1)),[True,True,False,True,False])
        for key,v in [('risk',.25),('ev',-1),('unusual',1)]:
            self.assertFalse(cup.allowed(dict(P,**{key:v}))[4])

    def test_stop_fills_next_sample(self):
        base,alt=cup.outcomes(decision(),P,[(10,2,10000),(32,.8,10000),(54,.7,10000)],11)
        self.assertEqual(alt[0],54)
        self.assertLess(alt[1],base[1])
        a,b=cup.outcomes(decision(),P,[(30,.6,10000),(101,2,10000)],11)
        self.assertEqual(a,b)

    def test_losses_do_not_stop_a_model(self):
        # 40 losing entries cost far more than any starting capital, all must be scored.
        rows=[(i,'mint%d'%i,*decision()[2:]) for i in range(40)]
        r=cup.replay(rows,{i:(11,P) for i in range(40)},{})
        for v in r['models']:
            self.assertEqual((v['n'],v['tokens']),(40,40))
            self.assertAlmostEqual(v['avg'],v['net']/40,2)
            self.assertEqual(v['net'],-v['dd'])
            self.assertEqual(v['curve'][-1],v['net'])
            self.assertAlmostEqual(v['ci'][0],v['ci'][1])
        self.assertLess(cup.pnl(1,1000,1,1000,False),0)

    def test_range_counts_tokens_not_entries(self):
        def run(mints):
            ops=[(i,[True]*5,(i+.5,1. if i%4<2 else -1.),None,m) for i,m in enumerate(mints)]
            return cup.portfolio(ops,0)
        self.assertIsNone(run(['same']*80)['ci'])
        single=run(range(80))['ci']
        paired=run([i//2 for i in range(80)])['ci']
        self.assertAlmostEqual(paired[1]/single[1],2**.5,1)

    def test_live_history_keeps_older_positions(self):
        import unittest.mock as mock
        now=1e6
        db=sqlite3.connect(':memory:')
        db.executescript("""CREATE TABLE decisions(decision_id,mint,ts,strategy,features_json,labelled_at,net_return_pct);
            CREATE TABLE decision_audits(decision_id,mode,entry_json,exit_json);""")
        # Opened two hours ago, closed ten minutes ago, plus the entry being scored.
        for i,t,end,net in (('old',now-7200,now-600,5),('new',now-5,None,None)):
            db.execute('INSERT INTO decisions VALUES(?,?,?,?,?,?,?)',(i,'mint',t,'fast','{}',end,net))
            db.execute("INSERT INTO decision_audits VALUES(?,'PAPER','{}','{}')",(i,))
        store=sqlite3.connect(':memory:')
        store.execute(cup.DDL)
        with mock.patch.object(cup,'forecast',return_value={}) as seen:
            cup.cycle(db,store,(now-100,),WalletIndex(),now,Path('missing'))
        self.assertEqual([r[0] for r in seen.call_args[0][1]],['new'])
        self.assertIn('old',[r[0] for r in seen.call_args[0][3]])

    def test_thin_keeps_ends(self):
        c=cup.thin(list(range(5000)))
        self.assertEqual((len(c),c[0],c[-1]),(400,0,4999))

    def test_study_cache_gives_same_result(self):
        import lab
        rows=[dict(id=i,mint='m%d'%i,ts=i*100.,ref=1.,liq=1e4+i,slip=2.,size=10.,age=5.,
                   pressure=None,accel=None,growth=None) for i in range(60)]
        ticks={r['id']:[(r['ts']+20*k,1+.02*(r['id']%40),1e4) for k in range(1,45)] for r in rows}
        preds={}
        for now in range(0,8000,500):
            seen=[r for r in rows if r['ts']<=now]
            cached=lab.study(seen,{r['id']:[t for t in ticks[r['id']] if t[0]<=now] for r in seen},now,0,preds)
        self.assertEqual(cached,lab.study(rows,ticks,now,0,{}))
        self.assertGreater(cached['metrics'][0][2],0)

    def test_no_late_or_missing_predictions(self):
        result=cup.replay([decision(),decision(2),decision(3,end=None)],{1:(100,P)},{})
        self.assertEqual((result['missing'],result['pending'],result['n']),(2,1,0))

    def test_no_future_market_data(self):
        rows=[decision(i,t=1,end=10) for i in range(6)]
        self.assertNotIn('market_win',cup.inputs(decision(),WalletIndex(),rows))
        self.assertEqual(cup.inputs(decision(t=11),WalletIndex(),rows)['market_win'],0)


class Feed(unittest.TestCase):
    def test_exclude_pool_and_missing_owners(self):
        j={'markets':[{'liquidityA':'pool','mintAAccount':{}}],
           'topHolders':[{'address':'pool','owner':'vault','pct':55},
                         {'owner':'owner','pct':5}]}
        x,_=snapshot(j,(10,{'owner':6,'missing':30}),20)
        self.assertEqual(x['w_top_pct'],5)
        self.assertEqual(x['w_large_down_pp'],1)

    def test_observations_and_webhook(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            db=sqlite3.connect(path/'lab-wallets.sqlite3')
            db.executescript(feed.DDL)
            now=time.time()
            db.execute("INSERT INTO ownership VALUES('token',?,?)",(now,json.dumps({'w_top_pct':5})))
            tx={'blockTime':now-2,'transaction':{'signatures':['sig']},
                'meta':{'preTokenBalances':[],'postTokenBalances':[{'owner':'wallet','mint':'token',
                'uiTokenAmount':{'amount':'10000','uiAmountString':'10000','decimals':0}}]}}
            for _ in range(2):
                feed.receive(tx,{'wallet'})
            feed.drain(db)
            self.assertEqual(db.execute('SELECT count(*) FROM deltas').fetchone()[0],1)
            db.close()
            idx=WalletIndex()
            idx.refresh_lab(path)
            before={'price':1}
            idx.attach('token',now,before)
            self.assertEqual(before,{'price':1})
            after={'price':1}
            idx.attach('token',now+10,after)
            self.assertEqual(after['w_top_pct'],5)
            self.assertEqual(after['w_large_in'],1)
            old={'price':1}
            idx.attach('token',now+310,old)
            self.assertEqual(old,{'price':1})
