"""Read-only mobile reports. PAPER and SHADOW never share an accounting balance."""
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path


def _reader(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return closing(db)


def paired(data_dir, trade_id):
    ledger = Path(data_dir) / "trades.sqlite3"
    shadow = Path(data_dir) / "shadow_wallet.sqlite3"
    if not ledger.is_file() or not shadow.is_file():
        return None
    with _reader(ledger) as db:
        row = db.execute("SELECT position_id FROM trades WHERE trade_id=? AND mode='PAPER' AND source!='transfer'",
                         (trade_id,)).fetchone()
    if row is None:
        return None
    with _reader(shadow) as db:
        trade = db.execute("SELECT cost,proceeds,reason,prediction,details FROM trades WHERE id=?",
                           (row["position_id"],)).fetchone()
    if trade is None:
        return None
    result = dict(trade)
    result["costs"] = json.loads(result.pop("details")).get("costs")
    return result


def performance(data_dir, now=None):
    now = time.time() if now is None else now
    path = Path(data_dir) / "shadow_wallet.sqlite3"
    if not path.is_file():
        return {}
    with _reader(path) as db:
        arms = {}
        for row in db.execute("""SELECT arm,closed,cost,proceeds,balance,prediction,details
                    FROM trades WHERE closed BETWEEN ? AND ? ORDER BY closed,id""", (now-30*86400, now)):
            stats = arms.setdefault(row["arm"],dict(n=0, modeled=0, net=0, costs={}, curve=[],
                                                    predictions=0, hits=0, accuracy=[], drawdown=0))
            pnl = row["proceeds"] - row["cost"]
            stats["net"] += pnl
            stats["n"] += 1
            stats["peak"] = max(stats.get("peak",row["balance"]-pnl),row["balance"])
            stats["drawdown"] = max(stats["drawdown"],stats["peak"]-row["balance"])
            stats["curve"].append([row["closed"],row["balance"]])
            costs = json.loads(row["details"]).get("costs")
            if costs:
                stats["modeled"] += 1
                for field in ("gross","total","slip","base","priority","tips","failed","close"):
                    stats["costs"][field] = stats["costs"].get(field,0) + (costs.get(field) or 0)
            if row["prediction"] is not None:
                stats["predictions"] += 1
                stats["hits"] += (row["prediction"] > 0) == (pnl > 0)
                stats["accuracy"].append([row["closed"],100*stats["hits"]/stats["predictions"]])
        for stats in arms.values():
            for field in ("curve","accuracy"):
                stats[field] = stats[field][-200:]
        return arms
