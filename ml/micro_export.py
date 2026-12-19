"""Export our own local wallet training results, verifying every holdout prediction."""

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path

from gui.micro_ai import score


def read_rows(root, name):
    with (root / name).open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            yield {
                k: v if k in ("wallet", "mint", "a", "b") else float(v) if v else None
                for k, v in row.items()
            }


def export(root):
    import joblib

    # Trusted local training artifact only. Do not copy the pickle into the web container.
    bundle = joblib.load(root / "fast_sale.joblib")
    estimator = bundle["model"]
    fields = ["sol", "cost", "prior", "rate", "earlier_wallets", "hour"]
    if bundle["features"] != fields:
        raise ValueError("Incompatible model features")
    trees = []
    for (predictor,) in estimator._predictors:
        trees.append(
            [
                [float(n["value"])]
                if n["is_leaf"]
                else [
                    int(n["feature_idx"]),
                    float(n["num_threshold"]),
                    int(n["left"]),
                    int(n["right"]),
                ]
                for n in predictor.nodes
            ]
        )
    model = {"base": float(estimator._baseline_prediction.item()), "trees": trees}
    report = json.loads((root / "report.json").read_text())
    rows = sorted(read_rows(root, "holdout.csv"), key=lambda x: x["prediction"])
    if (
        len(rows) != report["model"]["test"]
        or bundle["split"] != report["model"]["split"]
    ):
        raise ValueError("Inconsistent report and holdout")
    examples = defaultdict(list)
    for r in rows:
        if not math.isclose(
            score(model, [r[k] for k in fields]), r["prediction"], abs_tol=1e-8
        ):
            raise ValueError("Prediction mismatch")
        examples[r["wallet"]].append(
            {k: r[k] for k in ("mint", "ts", "prediction", "fast")}
        )
    bins = []
    for i in range(5):
        chunk = rows[i * len(rows) // 5 : (i + 1) * len(rows) // 5]
        bins.append(
            {
                "n": len(chunk),
                "expected": sum(r["prediction"] for r in chunk) / len(chunk),
                "observed": sum(r["fast"] for r in chunk) / len(chunk),
            }
        )
    times = [r["ts"] for r in read_rows(root, "entries.csv")]
    data = {
        "model": model,
        "report": report,
        "examples": examples,
        "bins": bins,
        "start": min(times),
        "stop": max(times),
        "wallets": list(read_rows(root, "wallets.csv")),
        "pairs": list(read_rows(root, "pairs.csv")),
    }
    tmp = root / "panel.tmp"
    tmp.write_text(json.dumps(data, allow_nan=False, separators=(",", ":")))
    tmp.replace(root / "panel.json")
    print(
        f"Verified {len(rows)} predictions, {len(data['wallets'])} wallets, {len(data['pairs'])} pairs"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "root", type=Path, default=Path("ml/data/wallets/analysis"), nargs="?"
    )
    export(parser.parse_args().root)
