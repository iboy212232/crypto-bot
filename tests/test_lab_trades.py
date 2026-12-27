import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import lab
import lab_trades


class Journal(unittest.TestCase):
    def build(self, root, trades):
        with closing(sqlite3.connect(root/'t.sqlite3')) as t, closing(sqlite3.connect(root/'e.sqlite3')) as e:
            t.execute("""CREATE TABLE trades(decision_id,position_id,mint,entry_ts,pnl_usd,pnl_pct,
                size_usd,reason,hold_min,mode)""")
            e.execute('CREATE TABLE decision_audits(decision_id,mode,entry_json,exit_json)')
            for i, (ts, pct, reason, hold, mode, audit) in enumerate(trades):
                t.execute('INSERT INTO trades VALUES(?,?,?,?,?,?,?,?,?,?)',
                          (f'd{i}', f'p{i}', f'm{i}', ts, pct, pct, 100, reason, hold, mode))
                if audit:
                    e.execute('INSERT INTO decision_audits VALUES(?,?,?,?)', (f'd{i}', 'PAPER', json.dumps(
                        {'entry_reference_price': 1, 'liquidity_usd': 20000}), json.dumps({'observed_exit_price': .9})))
            t.commit()
            e.commit()
        (root/'trail').write_text('\n'.join([
            json.dumps({'position_id': 'p0', 'trail': [[103, .9], [104, .8]]}),
            json.dumps({'position_id': 'p1', 'trail': [[230, .9]]}),  # too late to judge the entry
            '{torn']), encoding='utf-8')
        return lab_trades.report(root/'t.sqlite3', root/'e.sqlite3', root/'trail', 150, 999)

    def test_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.build(Path(tmp), [(100.5, -15, 'stop', .1, 'PAPER', True), (200, 30, 'target', 5, 'PAPER', True),
                                       (210, -10, 'new', None, 'PAPER', False), (220, 99, 'target', 5, 'LIVE', True)])
        json.dumps(r, allow_nan=False)
        before, live = r['before'], r['live']
        self.assertEqual((before['total']['n'], live['total']['n']), (1, 2))
        self.assertAlmostEqual(before['total']['gross'], -10)
        self.assertAlmostEqual(before['total']['cost'], 5)
        self.assertAlmostEqual(live['need'], .25)  # +30% against -10%
        self.assertIsNone(before['need'])
        labels = {s['title']: [x['label'] for x in s['rows']] for s in before['sections']}
        self.assertEqual(list(labels.values()),
                         [['Stop'], ['Do 15 s'], ['Lower by more than 5%'], ['≥ 20 tys. USD'], ['< 1%']])
        labels = {s['title']: [x['label'] for x in s['rows']] for s in live['sections']}
        self.assertEqual(labels['Exit reason'], ['Profit target', 'Other'])
        self.assertEqual(labels['First price after entry'], ['No data'])

    def test_empty_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.build(Path(tmp), [])
        self.assertIsNone(r['live']['total'])

    def test_new_filters(self):
        def row(liq, size):
            return dict(liq=liq, size=size, slip=2, accel=None, growth=None, pressure=None, ret=-10, usd=-1)
        found = {v['name']: v['n'] for v in lab.variants([row(20000, 200), row(19999, 100), row(30000, 100)])}
        self.assertEqual(found['Liquidity ≥ 20k USD'], 2)
        self.assertEqual(found['Position < 1% of liquidity'], 2)


if __name__ == '__main__':
    unittest.main()
