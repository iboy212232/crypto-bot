"""AI shadow test report: whether the entries the AI wanted to block (deny) did worse.

Usage: python tools/ai_shadow_report.py [ai_verdicts.jsonl]
We join the verdicts from the file by mint with the paper trades from the ledger (read-only).
"""
import json
import os
import sqlite3
import statistics
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MIN_N = 30   # below this the difference between the groups is noise


def load_verdicts(path):
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


def load_paper_trades(db_path):
    uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=5)
    try:
        cur = con.execute("SELECT mint, entry_ts, pnl_pct, pnl_usd FROM trades WHERE mode='PAPER'")
        return [dict(mint=m, entry_ts=e, pnl_pct=p, pnl_usd=u) for m, e, p, u in cur]
    finally:
        con.close()


def _group(trades):
    pct = [t["pnl_pct"] for t in trades if t["pnl_pct"] is not None]
    usd = [t["pnl_usd"] for t in trades if t["pnl_usd"] is not None]
    return dict(n=len(pct),
                mean_pct=statistics.mean(pct) if pct else None,
                win=(sum(1 for x in pct if x > 0) / len(pct)) if pct else None,
                sum_usd=sum(usd) if usd else None)


def build(verdicts, trades):
    ok = [v for v in verdicts if v.get("verdict")]
    first = {}   # first verdict per mint: yes AI "saw" candidate before entry
    for v in sorted(ok, key=lambda r: r["ts"]):
        first.setdefault(v["mint"], v)
    groups = {"allow": [], "deny": []}
    for t in trades:
        v = first.get(t["mint"])
        if v and t["entry_ts"] is not None and t["entry_ts"] >= v["ts"]:
            groups[v["verdict"]["action"]].append(t)
    lat = [v["latency_s"] for v in verdicts if v.get("latency_s") is not None]
    return dict(
        total=len(verdicts), errors=len(verdicts) - len(ok),
        median_latency_s=statistics.median(lat) if lat else None,
        deny_share=(sum(1 for v in first.values() if v["verdict"]["action"] == "deny") / len(first)) if first else None,
        allow=_group(groups["allow"]), deny=_group(groups["deny"]))


def _f(v, spec="{:+.2f}"):
    return "-" if v is None else spec.format(v)


def verdict_text(s):
    a, d = s["allow"], s["deny"]
    if a["n"] < MIN_N or d["n"] < MIN_N:
        return f"TOO LITTLE DATA: at least this many are needed {MIN_N} trades in each group (there is allow={a['n']}, deny={d['n']})."
    if d["mean_pct"] < a["mean_pct"]:
        return "The AI catches worse entries (deny is worse than allow on average). Worth testing further, but this is not proof yet."
    return "The AI does not tell better entries from worse: deny did not do worse than allow."


def main(argv):
    from ai_advisor import VERDICT_FILE
    from ml.ml_base.ledger_schema import default_ledger_path
    path = argv[1] if len(argv) > 1 else VERDICT_FILE
    db = default_ledger_path()
    if not Path(db).exists():
        print(f"No ledger {db}. Run the report where the bot runs (or set DEX_LEDGER_DB).")
        return 1
    s = build(load_verdicts(path), load_paper_trades(db))
    print(f"Verdicts: {s['total']} | API errors: {s['errors']} | median time: {_f(s['median_latency_s'], '{:.1f}')} s"
          f" | deny share: {_f(s['deny_share'], '{:.0%}')}")
    for name in ("allow", "deny"):
        g = s[name]
        print(f"{name:>5}: n={g['n']} | on average {_f(g['mean_pct'])}% | accuracy {_f(g['win'], '{:.0%}')} | sum {_f(g['sum_usd'])} USD")
    print("VERDICT:", verdict_text(s))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
