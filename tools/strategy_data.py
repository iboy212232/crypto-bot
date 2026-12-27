"""The dataset for strategy backtesting: trades.csv + bucket z dex_memory + exact liquidity from ai_asks."""
import csv
import json
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path


def _jsonl(path):
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def load_dataset(export_dir):
    d = Path(export_dir)
    with open(d / "trades.csv", encoding="utf-8", newline="") as f:
        trades = list(csv.DictReader(f))
    mem = defaultdict(list)
    for r in _jsonl(d / "dex_memory.jsonl"):
        mem[(r["mint"], r["arm"])].append(r)
    asks = defaultdict(list)
    for r in _jsonl(d / "ai_asks.jsonl"):
        if r.get("stage") == "entry":
            asks[(r["mint"], r["arm"])].append(r)
    for v in asks.values():
        v.sort(key=lambda r: r["ts"])
    rows = []
    for t in trades:
        if t["mode"] != "PAPER" or not t["pnl_pct"]:
            continue
        entry, exit_ = float(t["entry_ts"]), float(t["exit_ts"])
        row = dict(arm=t["arm"], pool=t["pool"], mint=t["mint"], name=t["name"], entry_ts=entry,
                   pnl_pct=float(t["pnl_pct"]), pnl_usd=float(t["pnl_usd"]), size=float(t["size_usd"]),
                   reason=t["reason"], hold=float(t["hold_min"] or 0), liq=None, age=None, bucket=None)
        # bucket: the memory entry with the closest exit time
        best = min(mem.get((t["mint"], t["arm"]), []), key=lambda r: abs(r["ts"] - exit_), default=None)
        if best and abs(best["ts"] - exit_) < 120:
            row["bucket"] = best["key"]
        a = asks.get((t["mint"], t["arm"]), [])
        i = bisect_right([r["ts"] for r in a], entry + 5) - 1
        if i >= 0 and entry - a[i]["ts"] < 300:
            row["liq"], row["age"] = a[i]["liq"], a[i]["age"]
        rows.append(row)
    rows.sort(key=lambda r: r["entry_ts"])
    return rows
