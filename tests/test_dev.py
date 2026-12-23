import unittest
import sqlite3
import struct
import base64

import dev_tracker as d
import dev_exits as e


class TestDev(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript(d.DDL)
        self.seq=[(i*20,1,5000) for i in range(1,16)]

    def test_log(self):
        mint=b'x'*32
        dev=b'y'*32
        payload=d.TRADE+mint+struct.pack('<QQB',100,1250000,0)+dev+struct.pack('<q',100)
        frame='Program data: '+base64.b64encode(payload).decode()
        v=dict(signature='sig',err=None,logs=['Program '+d.PUMP+' invoke [1]',frame,'Program '+d.PUMP+' success'])
        for _ in range(2):
            d.record(self.db,v,d.b58(dev),{d.b58(mint):99})
        self.assertEqual(self.db.execute("SELECT kind,qty FROM events").fetchall(),[('sell',1.25)])
        self.assertFalse(list(d.trades(dict(v,err='failed'))))
        self.assertFalse(list(d.trades(dict(v,logs=['Program fake invoke [1]',frame]))))
        self.assertFalse(list(d.trades(dict(v,logs=[frame]))))

    def test_budget(self):
        d.charge(self.db,'http',300)
        with self.assertRaises(d.Pause):
            d.charge(self.db,'http')

    def test_transfer(self):
        x=dict(owner='dev',mint='m',uiTokenAmount=dict(amount='100',decimals=2))
        tx=dict(meta=dict(err=None,preTokenBalances=[x],postTokenBalances=[]))
        self.assertEqual(list(d.transfer(tx,'dev',{'m'})),[('m',1.)])
        self.assertEqual(e.cutoffs(self.seq,[(21,'outflow',100)],100,0,[])[1:3],(14,14))

    def test_next(self):
        events=[(10,'sell',40),(40,'sell',10),(78,'sell',15),(190,'sell',50)]
        n,g,q,x=e.cutoffs(self.seq,events,100,0,[(10,300)])
        self.assertEqual((n,g,q),(14,2,3))
        self.assertEqual(x[1][0],.1)
        self.assertEqual(x[1][1],1)
        self.assertEqual(e.signals(events,20,40,100,1,0)[1],0)

    def test_baseline(self):
        rows=[((0,300,'id',{},[],2),[0,.4,0,.1],'m')]
        rep=e.compare(rows,{}, {},{},{},{})
        self.assertEqual([x['usd'] for x in rep['variants']],[2]*4)
        self.assertFalse(rep['ready'])

    def test_training(self):
        data=[([i%2,i%2],i%2) for i in range(40)]
        self.assertIsNone(e.train(data[:-1]))
        self.assertIsNone(e.train([([0,0],i%2) for i in range(50)]))
        self.assertGreater(e.train(data).predict_proba([[1,1]])[0,1],.6)

    def test_cohort(self):
        rows=[((0,300,'id',{},[],2),[0,.4,0,.1],'m')]
        rep=e.compare(rows,{'id':self.seq},{'m':(-2,'dev')},{'m':(-1,100,1)},
                      {('m','dev'):[(21,'sell',10)]},{'dev':[(10,300)]})
        self.assertEqual([x['early'] for x in rep['variants']],[0,1,0,0])
        self.assertEqual(rep['examples'],1)
