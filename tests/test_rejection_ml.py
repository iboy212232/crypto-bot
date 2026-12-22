import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
import rejection_ml as ml


class Research(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript("""
        CREATE TABLE rejections(rejection_id,mint,pool,detected_at,reason_code,source,metadata_json);
        CREATE TABLE observation_schedules(rejection_id,mint,pool,status,outcome,observed_at,price_usd,liquidity_usd);
        INSERT INTO rejections VALUES('1','m','p',100,'low','dex','{"price":2,"liq":1000}');
        INSERT INTO observation_schedules VALUES('1','m','p','done','OBSERVED',1100,3,2000),
        ('1','m','p','done','OBSERVED',1200,9,2000),
        ('1','m','q','done','OBSERVED',400,7,2000),
        ('1','m','p','done','UNKNOWN',450,3,2000),
        ('1','m','p','done','OBSERVED',500,NULL,2000),
        ('1','m','p','done','OBSERVED',5000,3,2000);
        """)

    def test_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            data,_ = ml.history(self.db, Path(tmp), 2000)
        self.assertEqual(list(data), [((10,22),'m')])
        row = next(iter(data.values()))
        self.assertEqual(row[4],1.5)
        self.assertNotIn('buyers',row[3])
        self.assertEqual(ml.metrics([row],[[.25,0,0]])[0][:6],[50,1,1,1,1,1])
        self.assertIsNone(ml.paper((*row[:-1],None)))
        self.assertIsNone(ml.features('{"price":0}',None,None))

    def test_forward(self):
        self.db.execute('create table forecasts(band,mint,rid,ts,p)')
        with tempfile.TemporaryDirectory() as tmp:
            data,_ = ml.history(self.db,Path(tmp),2000)
        report={'bands':[{'band':(10,22)}]}
        for ts,expected in [(1100,0),(99,0),(200,1)]:
            self.db.execute('delete from forecasts')
            self.db.execute("insert into forecasts values(10,'m','1',?,'[0.4,0,0]')",(ts,))
            ml.forward(self.db,data,report)
            self.assertEqual(report['bands'][0]['forward'][0][1],expected)


if __name__ == '__main__':
    unittest.main()
