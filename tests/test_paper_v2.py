import unittest
import sqlite3
import tempfile
from pathlib import Path
import meme_ml as ml
import lab_wallet_feed as feed
from meme_wallets import WalletIndex


class Paper(unittest.TestCase):
    def test_exit(self):
        ticks=[(i*20,1 if i<13 else 30000,12000 if i<13 else 13) for i in range(1,16)]
        self.assertEqual(ml.label('path',ticks,1,12000)[2],-10)

    def test_levels(self):
        db=sqlite3.connect(':memory:')
        db.execute('create table meme_wallet_predictions(kind,mint,id,ts,p)')
        rows={}
        for i,p in enumerate([.9,.25,.35,.45,.8]):
            m=str(i)
            rows[m]=(400*i,400*i+300,m,{},[True]*4,1)
            db.execute("insert into meme_wallet_predictions values('path',?,?,?,?)",
                       (m,m,400*i+1,str([0,p,0,.25 if i==4 else .1])))
        report=dict(started=1,groups={'path':{}})
        ml.evaluate(db,{'path':rows},report)
        self.assertEqual([v['n'] for v in report['groups']['path']['variants']],[3,2,1])
        db.close()

    def test_launch(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            db=sqlite3.connect(root/'lab-wallets.sqlite3')
            db.executescript(feed.DDL)
            feed.active=True
            for _ in range(2):
                feed.launch(dict(txType='create',mint='m',initialBuy=5,solAmount=.1))
            feed.drain(db)
            self.assertEqual(feed.status(db,'ok')['launches'],1)
            idx=WalletIndex()
            idx.creator['m']=(1,'dev')
            idx.refresh_lab(root)
            t=idx.initial['m'][0]
            x={}
            idx.attach('m',t,x)
            self.assertNotIn('w_dev_initial_buy',x)
            idx.attach('m',t+1,x)
            self.assertEqual(x['w_dev_initial_buy'],5)
            db.close()

    def test_rotation(self):
        db=sqlite3.connect(':memory:')
        db.execute('create table scan_events(mint,ts,stage,price,liq_usd)')
        for i in (1,2):
            db.execute("insert into scan_events values(?,?,'shortlisted',1,1)",(str(i)*32,i))
        feed.cooldown['2'*32]=500
        self.assertEqual(feed.choose(db,{},100),'1'*32)
        self.assertEqual(feed.choose(db,{'2'*32:(10,{})},100),'2'*32)
        db.close()
