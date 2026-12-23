"""Breakdown of the whole PAPER trade journal. Read-only."""
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from statistics import mean

from lab_tournament import margin
from rejection_ml import number

REASONS = {'target': 'Cel zysku', 'stop': 'Stop', 'trailing': 'Stop kroczący', 'czas': 'Limit czasu',
           'liq-collapse': 'Załamanie płynności', 'brak-danych': 'Brak ceny'}
SECTIONS = (
    ('Czas trzymania', 'hold', (.25, 1, 3, 10), ('Do 15 s', '15–60 s', '1–3 min', '3–10 min', 'Od 10 min')),
    ('Pierwsza cena po wejściu', 'first', (-5, 5), ('Niższa o ponad 5%', 'W granicach 5%', 'Wyższa o 5% lub więcej')),
    ('Płynność przy wejściu', 'liq', (5000, 10000, 20000),
     ('< 5 tys. USD', '5–10 tys. USD', '10–20 tys. USD', '≥ 20 tys. USD')),
    ('Pozycja względem płynności', 'share', (1, 2), ('< 1%', '1–2%', '≥ 2%')),
)


def first_prices(path):
    """First observed (ts, price) per position. A torn or old line is skipped."""
    out = {}
    try:
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    out[row['position_id']] = tuple(row['trail'][0])
                except (ValueError, KeyError, IndexError, TypeError):
                    continue
    except FileNotFoundError:
        pass
    return out


def load(trades, events, trail_path):
    def connect(path):
        return closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=2))
    with connect(events) as db:
        audits = {i: (a, b) for i, a, b in db.execute(
            "SELECT decision_id,entry_json,exit_json FROM decision_audits WHERE mode='PAPER'")}
    first = first_prices(trail_path)
    rows = []
    with connect(trades) as db:
        for did, pid, mint, opened, usd, pct, size, reason, hold in db.execute(
                """SELECT decision_id,position_id,mint,entry_ts,pnl_usd,pnl_pct,size_usd,reason,hold_min
                FROM trades WHERE mode='PAPER' AND pnl_pct IS NOT NULL AND pnl_usd IS NOT NULL
                AND entry_ts IS NOT NULL"""):
            a, b = (json.loads(v or '{}') for v in audits.get(did, (None, None)))
            ref, out, liq = (number(v) for v in (a.get('entry_reference_price'),
                             b.get('observed_exit_price'), a.get('liquidity_usd')))
            ts, price = first.get(pid, (None, None))
            # A price seen later than 10 s says nothing about the quote used for entry.
            early = ref and price and 0 <= ts-int(opened) <= 10
            rows.append(dict(mint=mint, ts=opened, usd=usd, pct=pct, reason=reason, hold=hold, liq=liq,
                             gross=100*(out/ref-1) if ref and out else None,
                             share=100*size/liq if size and liq else None,
                             first=100*(price/ref-1) if early else None))
    return rows


def summary(label, rows):
    if not rows:
        return None
    avg = mean(r['pct'] for r in rows)
    tokens = defaultdict(list)
    for r in rows:
        tokens[r['mint']].append(r['pct'])
    known = [r for r in rows if r['gross'] is not None]
    return dict(label=label, n=len(rows), wins=sum(r['pct'] > 0 for r in rows), avg=round(avg, 2),
                margin=margin(tokens), usd=round(sum(r['usd'] for r in rows), 2),
                gross=round(mean(r['gross'] for r in known), 2) if known else None,
                cost=round(mean(r['gross']-r['pct'] for r in known), 2) if known else None)


def breakdown(rows):
    groups = [('Powód wyjścia', [summary(name, [r for r in rows if r['reason'] == key])
                                 for key, name in REASONS.items()] +
               [summary('Inny', [r for r in rows if r['reason'] not in REASONS])])]
    for title, field, cuts, labels in SECTIONS:
        by = defaultdict(list)
        for r in rows:
            by[-1 if r[field] is None else sum(r[field] >= c for c in cuts)].append(r)
        groups.append((title, [summary(name, by[i]) for i, name in enumerate(labels)] +
                       [summary('Brak danych', by[-1])]))
    wins = [r['pct'] for r in rows if r['pct'] > 0]
    losses = [r['pct'] for r in rows if r['pct'] <= 0]
    gain, loss = mean(wins) if wins else None, mean(losses) if losses else None
    return dict(total=summary('Razem', rows), gain=gain, loss=loss,
                # Share of wins at which average gains cover average losses.
                need=-loss/(gain-loss) if wins and losses else None,
                sections=[dict(title=t, rows=[x for x in xs if x]) for t, xs in groups])


def report(trades, events, trail_path, start, now):
    rows = load(trades, events, trail_path)
    return dict(updated=now, start=start,
                live=breakdown([r for r in rows if r['ts'] >= start]),
                before=breakdown([r for r in rows if r['ts'] < start]))
