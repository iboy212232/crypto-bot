"""Raport testu AI shadow: czy wejścia, które AI chciało zablokować (deny), wypadły gorzej.

Użycie: python tools/ai_shadow_report.py [ai_verdicts.jsonl]
Werdykty z pliku łączymy po mincie z papierowymi transakcjami z ledgera (tylko do odczytu).
"""
import json
import os
import sqlite3
import statistics
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MIN_N = 30   # poniżej tego różnica między grupami to szum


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
    first = {}   # pierwszy werdykt per mint: tak AI "widziało" kandydata przed wejściem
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
        return f"ZA MAŁO DANYCH: potrzeba min. {MIN_N} transakcji w każdej grupie (jest allow={a['n']}, deny={d['n']})."
    if d["mean_pct"] < a["mean_pct"]:
        return "AI wyłapuje gorsze wejścia (deny średnio gorsze niż allow). Warto je testować dalej, to jeszcze nie dowód."
    return "AI nie odróżnia lepszych wejść od gorszych: deny nie wypadło gorzej niż allow."


def main(argv):
    from ai_advisor import VERDICT_FILE
    from ml.ml_base.ledger_schema import default_ledger_path
    path = argv[1] if len(argv) > 1 else VERDICT_FILE
    db = default_ledger_path()
    if not Path(db).exists():
        print(f"Brak ledgera {db}. Uruchom raport tam, gdzie działa bot (albo ustaw DEX_LEDGER_DB).")
        return 1
    s = build(load_verdicts(path), load_paper_trades(db))
    print(f"Werdykty: {s['total']} | błędy API: {s['errors']} | mediana czasu: {_f(s['median_latency_s'], '{:.1f}')} s"
          f" | udział deny: {_f(s['deny_share'], '{:.0%}')}")
    for name in ("allow", "deny"):
        g = s[name]
        print(f"{name:>5}: n={g['n']} | średnio {_f(g['mean_pct'])}% | trafność {_f(g['win'], '{:.0%}')} | suma {_f(g['sum_usd'])} USD")
    print("WERDYKT:", verdict_text(s))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
