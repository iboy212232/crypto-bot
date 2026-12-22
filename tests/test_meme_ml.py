import sqlite3
import unittest
from unittest.mock import patch
import meme_ml as m


class Meme(unittest.TestCase):
    def path(self, values):
        return m.label('path',[(20*i,v,5000) for i,v in enumerate(values+[1]*12,1)],1,5000)

    def test_order(self):
        self.assertEqual(self.path([1,.6,3])[1],[False,False,False,True])
        self.assertEqual(self.path([1,1.6,.6])[1],[True,True,False,False])
        self.assertLess(self.path([1,1.6,.6])[2],0)

    def test_missing(self):
        self.assertIsNone(m.label('path',[(i,1,1000) for i in range(1,201)],1,1000))
        self.assertIsNone(m.label('fast',[(14,2,1000),(70,2,1000)],1,1000))
        self.assertEqual(m.label('fast',[(15,1,1000),(20,2,1000)],1,1000)[1],[False]*3)
        self.assertEqual(m.label('late',[(1400,10,1000)],1,1000)[1],[True,True,True,False])

    def test_future(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('create table meme_wallet_predictions(kind,mint,id,ts,p)')
        db.execute("""insert into meme_wallet_predictions values('fast','a','id',16,'[0,0,0]')""")
        report={'groups':{'fast':{}}}
        m.evaluate(db,{'fast':{'a':(0,20,'id',{},[True]*3,None)}},report)
        self.assertEqual(report['groups']['fast']['forward']['stats'][0][1],0)

    def test_split(self):
        rows={i:(i,i+3,str(i),{'reason':'test','phase':'launch'},[False]*3,None) for i in range(40)}
        with patch.object(m,'fit') as fit:
            _,rep=m.train({'fast':rows},0)
            self.assertEqual(rep['groups']['fast']['train'],29)
            self.assertEqual(len(fit.call_args_list[0].args[0]),29)


if __name__=='__main__':
    unittest.main()
