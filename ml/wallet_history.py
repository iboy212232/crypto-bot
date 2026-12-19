"""Offline audit of the wallet collector. Run python -m ml.wallet_history DATABASE."""
import argparse
import csv
import json
import math
import sqlite3
from collections import Counter, defaultdict, deque
from itertools import groupby
from pathlib import Path


def positions(rows):
    """Rows for a single wallet and mint ordered by time. Never infer sale proceeds across gaps."""
    if len({r["quote"] for r in rows}) > 1:
        yield dict(status="mixed_quote")
        return
    position = None
    for ts, events in groupby(rows, key=lambda r: r["ts"]):
        events = list(events)
        if len({e["side"] for e in events}) > 1:
            yield dict(status="ambiguous_second")
            return
        if position is None:
            if events[0]["side"] == "sell":
                yield dict(status="unknown_inventory")
                return
            position = dict(quote=events[0]["quote"], start=ts, bought=0., sold=0.,
                            spent=0., received=0., first_sale_s=None)
        for event in events:
            if event["side"] == "buy":
                position["bought"] += event["amount"]
                position["spent"] += event["cost"]
            else:
                position["sold"] += event["amount"]
                position["received"] += event["cost"]
                if position["first_sale_s"] is None:
                    position["first_sale_s"] = ts - position["start"]
        if math.isclose(position["sold"], position["bought"], rel_tol=1e-9):
            yield dict(position, status="matched", end=ts,
                       gross=position["received"] - position["spent"])
            position = None
        elif position["sold"] > position["bought"]:
            yield dict(position, status="oversold")
            return
    if position:
        yield dict(position, status="unclosed")


def samples(groups, cutoff):
    # First observed action only. Do not select entries based on eventual position closure.
    entries = []
    for (wallet, mint), rows in groups.items():
        first = rows[0]
        ts = first["ts"]
        if first["side"] != "buy" or (len(rows) > 1 and rows[1]["ts"] == ts):
            continue
        if ts + 60 > cutoff:
            continue
        fast = any(r["side"] == "sell" and r["ts"] <= ts + 60 for r in rows)
        entries.append(dict(wallet=wallet, mint=mint, ts=ts, sol=int(first["quote"] == "SOL"),
                            cost=first["cost"], fast=int(fast)))
    history = defaultdict(Counter)
    seen = Counter()
    pending = deque()
    entries.sort(key=lambda e: e["ts"])
    for ts, batch in groupby(entries, key=lambda e: e["ts"]):
        while pending and pending[0]["ts"] + 60 < ts:
            old = pending.popleft()
            history[old["wallet"]].update(n=1, fast=old["fast"])
        batch = list(batch)
        for e in batch:
            h = history[e["wallet"]]
            e.update(prior=h["n"], rate=(h["fast"] + 1) / (h["n"] + 2),
                     earlier_wallets=seen[e["mint"]], hour=ts // 3600 % 24)
        pending.extend(batch)
        seen.update(e["mint"] for e in batch)
    return entries


def evaluate(entries, out):
    import joblib
    import pandas as pd
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.metrics import roc_auc_score, brier_score_loss

    df = pd.DataFrame(entries)
    split = int(df.ts.iloc[len(df) * 4 // 5])
    train = df[df.ts + 60 < split]
    test = df[df.ts >= split].copy()
    features = ["sol", "cost", "prior", "rate", "earlier_wallets", "hour"]
    model = HistGradientBoostingClassifier(max_leaf_nodes=12, max_iter=80,
                                           early_stopping=False, random_state=42)
    model.fit(train[features], train.fast)
    test["prediction"] = model.predict_proba(test[features])[:, 1]
    test.to_csv(out / "holdout.csv", index=False)
    joblib.dump(dict(model=model, features=features, split=split), out / "fast_sale.joblib")
    result = dict(train=len(train), test=len(test), split=split, frequency=test.fast.mean())
    for name in ("rate", "prediction"):
        result[name] = dict(auc=float(roc_auc_score(test.fast, test[name])),
                            brier=float(brier_score_loss(test.fast, test[name])))
    return result


def write_csv(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--train", action="store_true")
    args = parser.parse_args()
    out = args.database.parent / "analysis"
    out.mkdir(exist_ok=True)
    db = sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    wallets = {r[0]: Counter() for r in db.execute("SELECT addr FROM rpc_jobs")}
    for w, n in db.execute("SELECT addr,count(*) FROM decoded GROUP BY addr"):
        wallets[w]["decoded"] = n
    groups = defaultdict(list)
    for r in db.execute("SELECT * FROM trades ORDER BY ts,sig"):
        groups[r["wallet"], r["mint"]].append(r)
        wallets[r["wallet"]]["swaps"] += 1
    cutoff = db.execute("SELECT max(ts) FROM trades").fetchone()[0]
    db.close()
    records = []
    for (w, m), rows in groups.items():
        for p in positions(rows):
            records.append(dict(wallet=w, mint=m, **p))
            if p["status"] == "matched" and p["quote"] == "SOL":
                wallets[w]["matched_sol"] += 1
                wallets[w]["positive_sol"] += int(p["gross"] > 0)
                wallets[w]["gross_sol"] += p["gross"]
    entries = samples(groups, cutoff)
    for e in entries:
        wallets[e["wallet"]].update(entries=1, fast=e["fast"])
    summary = []
    for w, h in wallets.items():
        summary.append(dict(wallet=w, **{k: h[k] for k in
            ("decoded", "swaps", "matched_sol", "positive_sol", "entries", "fast")},
            gross_sol=h["gross_sol"] if h["matched_sol"] else None,
            fast_rate=h["fast"]/h["entries"] if h["entries"] else None))
    write_csv(out / "wallets.csv", summary)
    write_csv(out / "positions.csv", records)
    write_csv(out / "entries.csv", entries)
    report = dict(wallets=len(wallets), decoded=sum(h["decoded"] for h in wallets.values()),
                  swaps=sum(map(len, groups.values())), pairs=len(groups),
                  statuses=Counter(r["status"] for r in records), entries=len(entries),
                  fast=sum(e["fast"] for e in entries))
    if args.train:
        report["model"] = evaluate(entries, out)
    data = json.dumps(report, indent=2)
    (out / "report.json").write_text(data + "\n")
    print(data)


if __name__ == "__main__":
    main()
