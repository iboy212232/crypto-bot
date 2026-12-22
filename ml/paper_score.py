"""Evaluate saved forward predictions against outcomes available after prediction."""
import json
import sqlite3
from pathlib import Path
from statistics import mean


def score(db, log):
    rows = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    closed, selected, excluded = [], [], 0
    con = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        for record in rows:
            outcome = con.execute(
                "SELECT labelled_at,net_return_pct FROM decisions WHERE decision_id=?",
                (record["id"],)).fetchone()
            if not outcome or outcome[0] is None:
                continue
            if not record["ts"] <= record["predicted_at"] < outcome[0] or outcome[1] is None:
                excluded += 1
                continue
            closed.append(abs(record["prediction"] - outcome[1]))
            if record["prediction"] > 0:
                selected.append(outcome[1])
    finally:
        con.close()
    return dict(observed=len(rows), evaluated=len(closed), excluded=excluded,
                pending=len(rows)-len(closed)-excluded, mae=mean(closed) if closed else None,
                positive_evaluated=len(selected), mean_net_pct=mean(selected) if selected else None)


if __name__ == "__main__":
    from ml.ml_base.train import DEFAULT_DB
    print(json.dumps(score(DEFAULT_DB, Path("paper_forward.jsonl")), indent=2))
