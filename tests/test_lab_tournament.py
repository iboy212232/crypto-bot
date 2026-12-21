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

    def test_limits_and_costs(self):
        r=cup.replay([decision(i) for i in range(4)],{i:(11,P) for i in range(4)},{})
        for v in r['models']:
            self.assertEqual((v['n'],v['blocked']),(3,1))
            self.assertEqual(v['net'],-v['dd'])
            self.assertEqual(v['curve'][-1],v['net'])
        self.assertLess(cup.pnl(1,1000,1,1000,False),0)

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
