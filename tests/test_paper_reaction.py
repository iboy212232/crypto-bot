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
        self.rows=[(rid,'token',10,'fast','{}','{}',None,None) for rid in ('a','b')]
        self.bundle=(9,100,[Model(),Model()])

    def test_same_token_and_no_late_results(self):
        with patch.object(p.time,'time',return_value=11):
            p.record(self.db,self.bundle,self.rows)
            p.record(self.db,self.bundle,self.rows)
        self.db.executemany('INSERT INTO decisions VALUES(?,?,?)',[('a',12,15),('b',11,-20)])
        p.settle(self.db,self.db)
        r=p.report(self.db,self.bundle,{})
        self.assertEqual((r['saved'],r['pending'],r['forward']['n']),(2,0,1))
        self.assertEqual(r['forward']['brier'],[.36,.36])

    def test_exclude_closed_and_before_cutoff(self):
        p.record(self.db,self.bundle,[(*self.rows[0][:6],12,1),('b','token',8,*self.rows[1][3:])])
        self.assertEqual(p.report(self.db,self.bundle,{})['saved'],0)

    def test_ownership_time(self):
        row=(*self.rows[0][:5],'{"lab_ownership":{"seen":11,"w_top_pct":30}}',None,None)
        self.assertNotIn('w_top_pct',p.vector(row,True))
