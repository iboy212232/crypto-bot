import json
import sqlite3
import unittest
from unittest.mock import patch

import paper_reaction as p


class Model:
    def predict(self, xs):
        return [[.4,.2] for _ in xs]


class TestReaction(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute(p.DDL)
        self.db.execute('CREATE TABLE decisions(decision_id,labelled_at,net_return_pct)')
        self.rows=[(rid,'token',10,'fast','{}','{}',None,None,None) for rid in ('a','b')]
        self.bundle=(9,100,[Model(),Model(),Model()])

    def test_same_token_and_no_late_results(self):
        with patch.object(p.time,'time',return_value=11):
            p.record(self.db,self.bundle,self.rows)
            p.record(self.db,self.bundle,self.rows)
        self.db.executemany('INSERT INTO decisions VALUES(?,?,?)',[('a',12,15),('b',11,-20)])
        p.settle(self.db,self.db)
        r=p.report(self.db,self.bundle,{})
        self.assertEqual((r['saved'],r['pending'],r['forward']['n']),(2,0,1))
        self.assertEqual(r['forward']['brier'],[.36,.36])
        self.assertEqual((r['intel']['n'],r['intel']['brier']),(1,[.36,.36,.36]))

    def test_exclude_closed_and_before_cutoff(self):
        p.record(self.db,self.bundle,[(*self.rows[0][:6],12,1),('b','token',8,*self.rows[1][3:])])
        self.assertEqual(p.report(self.db,self.bundle,{})['saved'],0)

    def test_ownership_time(self):
        row=(*self.rows[0][:5],'{"lab_ownership":{"seen":11,"w_top_pct":30}}',None,None,None)
        self.assertNotIn('w_top_pct',p.vector(row,True))

    def test_old_store_gets_third_forecast(self):
        old=sqlite3.connect(':memory:')
        self.addCleanup(old.close)
        old.execute(p.DDL.replace(', extra REAL',''))
        old.execute("INSERT INTO paired_v1 VALUES('old',1,2,0,'fast',.4,.4,.2,3,5)")
        p.prepare(old)
        p.prepare(old)
        r=p.report(old,self.bundle,{})
        self.assertEqual((r['forward']['n'],r['intel']['n']),(1,0))

    def test_intel_only_in_third_variant(self):
        intel={'rugcheck_score':7,'lp_locked_pct_max':None,'mint_authority_set':False,
               'launchpad':'pump_fun','risk_names':['Low Liquidity'],'risk_danger':[],
               'creator':'ADDR'}
        row=(*self.rows[0][:4],'{"smart_money_count":3,"rug_ratio":null}','{}',None,None,json.dumps(intel))
        x=p.vector(row,2)
        self.assertEqual((x['rugcheck_score'],x['mint_authority_set'],x['smart_money_count'],
                          x['launchpad'],x['risk:Low Liquidity'],x['danger_count']),(7,0,3,'pump_fun',1,0))
        self.assertFalse({'lp_locked_pct_max','rug_ratio'} & x.keys())
        self.assertNotIn('ADDR',map(str,x.values()))
        self.assertFalse({'rugcheck_score','smart_money_count'} & p.vector(row,True).keys())
        # Failed report must stay unknown, not "no risks".
        failed=(*row[:8],json.dumps({'rugcheck_score':None,'risk_names':[],'risk_danger':[]}))
        self.assertNotIn('danger_count',p.vector(failed,2))

    def test_reads_entries_without_intel_table(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript("""CREATE TABLE decisions(decision_id,mint,ts,strategy,features_json,labelled_at,net_return_pct);
            CREATE TABLE decision_audits(decision_id,mode,entry_json);
            INSERT INTO decisions VALUES('a','m',5,'fast','{}',NULL,NULL);
            INSERT INTO decision_audits VALUES('a','PAPER','{}');""")
        self.assertIsNone(p.entries(db,0)[0][8])
        db.executescript("""CREATE TABLE token_intel(decision_id,ts,mint,intel_json);
            INSERT INTO token_intel VALUES('a',5,'m','{"rugcheck_score":1}');""")
        self.assertEqual(p.vector(p.entries(db,0)[0],2)['rugcheck_score'],1)

    def test_backtest_scores_three_variants(self):
        rows=[(str(i),f'm{i}',1000+i*10,'fast','{"liquidity_usd":%d}'%(1000+i),'{}',1005+i*10,
               5 if i%3 else -40,json.dumps({'rugcheck_score':i})) for i in range(150)]
        back=p.history(rows)
        self.assertEqual((back['n'],len(back['brier'])),(30,3))
        self.assertEqual(back['coverage'],dict(n=150,rugcheck=150,gmgn=0))
