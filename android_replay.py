"""Replay local PAPER closes in integer lamports. Never writes to either wallet."""
import math
import time
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


def simulate(rows, balance, reserve, amount, cost_bps):
    if (any(type(x) is not int or not 0 <= x <= 10**14 for x in (balance,reserve,amount,cost_bps))
            or not amount or cost_bps > 10000):
        raise ValueError("Check the SOL amounts and a cost from 0 to 10000 bp.")
    zone = ZoneInfo("Europe/Warsaw")
    def day(ts):
        return datetime.fromtimestamp(ts, zone).date()
    start = peak = balance
    executed = wins = daily = drawdown = busy = 0
    last_day = None
    stop = ""
    history = []
    for row in sorted(rows, key=lambda r: r["entry_ts"] or 0):
        entry, exit_, pct = row["entry_ts"], row["exit_ts"], row["pnl_pct"]
        event = dict(name=row["name"] or "?", closed=exit_, balance=None, pnl=None)
        history.append(event)
        if not entry or not exit_ or not 0 < entry <= exit_ < 253402214400 or pct is None or not math.isfinite(pct):
            event["skip"] = "No data"
        elif entry < busy:
            event["skip"] = "Position open"
        elif stop:
            event["skip"] = stop
        elif last_day == day(entry) and daily >= 5_000_000:
            event["skip"] = "Daily limit"
        elif balance < reserve + amount:
            event["skip"] = "Rezerwa SOL"
        else:
            busy = exit_
            if day(exit_) != last_day:
                last_day, daily = day(exit_), 0
            pnl = max(-amount, math.floor(amount * (pct - cost_bps/100) / 100 + .5))
            executed += 1
            wins += pnl > 0
            balance += pnl
            daily += max(0, -pnl)
            peak = max(peak,balance)
            drawdown = max(drawdown,peak-balance)
            event.update(balance=balance,pnl=pnl)
            if start - balance >= 10_000_000:
                stop = "Total limit"
            elif drawdown >= 5_000_000:
                stop = "Drop from the peak"
    return dict(balance=balance, net=balance-start, drawdown=drawdown, executed=executed,
                wins=wins, total=len(history), history=history, stop=stop)


def run(data_dir, options):
    if not isinstance(options, dict) or not options.get("arm"):
        raise ValueError("Choose a strategy")
    days = options.get("days",0)
    if type(days) is not int or days not in (0, 1, 7, 30):
        raise ValueError("Unknown period")
    after = time.time()-days*86400 if days else 0
    path = Path(data_dir) / "trades.sqlite3"
    rows = []
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""SELECT arm,name,entry_ts,exit_ts,pnl_pct FROM trades
                WHERE mode='PAPER' AND source!='transfer'
                ORDER BY exit_ts DESC,seq DESC LIMIT 200""").fetchall()
    selected = [r for r in rows if r["arm"] == options["arm"] and (not days or (r["exit_ts"] or 0)>=after)]
    result = simulate(selected,
                    options.get("balance",50_000_000), options.get("reserve",20_000_000),
                    options.get("amount",5_000_000), options.get("cost_bps",0))
    amount = options.get("amount",5_000_000)
    fee = options.get("cost_bps",0)
    baseline = simulate(selected,options.get("balance",50_000_000),options.get("reserve",20_000_000),amount,0)
    result.update(baseline=baseline["net"],costs=result["executed"]*((amount*fee+5000)//10000),
                  arm=options["arm"],days=days,bps=fee,amount=amount)
    return result
