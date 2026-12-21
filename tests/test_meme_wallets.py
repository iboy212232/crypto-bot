import sqlite3
import unittest

from meme_wallets import WalletIndex, snapshot


class TestWallets(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript("""
        CREATE TABLE pump_launches(mint,creator,ts);
        CREATE TABLE copy_signals(token,address,ts,observed_at,action,token_amount,data_quality);
        INSERT INTO pump_launches VALUES ('old','creator',1),('mint','creator',50),('next','creator',60);
        INSERT INTO copy_signals VALUES
          ('mint','creator',75,73,'sell',2000,'ok'),
          ('mint','a',65,60,'buy',1000,'OK'),
          ('mint','b',101,90,'sell',2000,'OK'),
          ('mint','c',90,100,'sell',2000,'OK'),
          ('mint','d',65,60,'sell',2000,'bad'),
          ('mint','e',65,-500,'sell',2000,'OK');
        """)

    def test_strict_cutoff_and_idempotence(self):
        idx=WalletIndex()
        idx.refresh(self.db)
        idx.refresh(self.db)
        x={'price':1}
        idx.attach('mint',100,x)
        self.assertEqual(x['w_dev_prior'],1)
        self.assertEqual(x['w_dev_out'],1)
        self.assertEqual(x['w_large_in'],1)
        self.assertNotIn('w_large_out',x)
        self.assertEqual(x['w_tracked_out'],1)
        early={'price':1}
        idx.attach('mint',50,early)
        self.assertEqual(early,{'price':1})
        self.db.execute("INSERT INTO copy_signals VALUES('mint','a',95,90,'sell',2000,'OK')")
        idx.refresh(self.db)
        y={'price':1}
        idx.attach('mint',100,y)
        self.assertEqual(y['w_large_out'],1)

    def test_only_common_owners(self):
        raw={'creator':'dev','topHolders':[{'owner':'dev','pct':2},{'owner':'big','pct':1.2}]}
        x,_=snapshot(raw,(30,{'dev':5,'big':2,'gone':18}),60)
        self.assertEqual(x['w_dev_delta_pp'],-3)
        self.assertAlmostEqual(x['w_large_down_pp'],.8)
        self.assertNotIn('dev',x.values())
        self.assertEqual(snapshot({},None,1)[0],{})
        self.assertNotIn('w_large_up_pp',snapshot(raw,(70,{'big':1}),60)[0])
