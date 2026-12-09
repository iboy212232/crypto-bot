"""Controlled, shadow-only learning of position-size multipliers.

Learns from closed PAPER trades (trades.csv / trades.sqlite3 joined with
dex_memory.jsonl, which carries the liq/age/m5 bands seen at entry) and
proposes an `alloc_mult` per entry cell. NOTHING is applied to the bot: the
proposal is validated out of sample (walk-forward, clustered bootstrap) and
only logged next to what the bot actually did.

Safety limits: multiplier range, max step per proposal, min trades per
feature level and overall, every change logged, rollback to parent.

Extra features (e.g. from Etap C logging): add a categorical column to the
frame and pass its name in `cat_features`.
"""

import json
import sqlite3
import time
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

from .db import DEFAULT_DB
from memory import _band_age, _band_liq, _band_m5

CAT_FEATURES = ("arm", "liq_b", "age_b", "m5_b")
MULT_MIN, MULT_MAX, MULT_STEP, MAX_STEP_CHANGE = 0.25, 1.25, 0.25, 0.25
MIN_TRAIN, MIN_LEVEL_N, TEST_BLOCK, MIN_OOS = 400, 30, 150, 300
RIDGE, TARGET_CLIP, PNL_SCALE = 50.0, 100.0, 15.0
MIN_POSITIVE_FOLDS = 0.6


# ---------------------------------------------------------------- data
def build_dataset(trades_path, memory_path):
    """Closed trades + entry bands. Trades without a memory event are dropped."""
    tp = Path(trades_path)
    if tp.suffix == ".csv":
        t = pd.read_csv(tp)
    else:
        con = sqlite3.connect(f"file:{tp}?mode=ro", uri=True)
        try:
            t = pd.read_sql("SELECT * FROM trades", con)
        finally:
            con.close()
    t = t[["trade_id", "arm", "pool", "mint", "entry_ts", "exit_ts", "size_usd", "pnl_usd", "pnl_pct"]].dropna()
    with open(memory_path, encoding="utf-8") as fh:
        mem = pd.DataFrame([json.loads(line) for line in fh if line.strip()])
    parts = mem["key"].str.split("|", expand=True)
    mem = mem.assign(liq_b=parts[1], age_b=parts[2], m5_b=parts[3])[["mint", "arm", "ts", "liq_b", "age_b", "m5_b"]]
    mem["ts"] = mem["ts"].astype(float)
    d = pd.merge_asof(t.sort_values("exit_ts"), mem.sort_values("ts"), left_on="exit_ts", right_on="ts",
                      by=["mint", "arm"], tolerance=10, direction="nearest")
    d = d.dropna(subset=["liq_b"]).drop(columns="ts")
    return d.sort_values("entry_ts").reset_index(drop=True)


def cell_key(arm, liq, age_min, pc_m5):
    return f"{arm}|{_band_liq(liq)}|{_band_age(age_min)}|{_band_m5(pc_m5)}"


# ---------------------------------------------------------------- model
def _design(frame, levels):
    cols = [(f, v) for f, vs in levels.items() for v in vs]
    X = np.zeros((len(frame), len(cols) + 1))
    X[:, 0] = 1.0
    for j, (f, v) in enumerate(cols, 1):
        X[:, j] = (frame[f].to_numpy() == v)
    return X


def fit(train, cat_features=CAT_FEATURES):
    """Additive ridge on one-hot bands; levels with < MIN_LEVEL_N trades are ignored."""
    levels = {f: sorted(v for v, n in train[f].value_counts().items() if n >= MIN_LEVEL_N) for f in cat_features}
    X = _design(train, levels)
    y = train["pnl_pct"].clip(-TARGET_CLIP, TARGET_CLIP).to_numpy()
    pen = np.eye(X.shape[1]) * RIDGE
    pen[0, 0] = 0.0
    return {"levels": levels, "beta": np.linalg.solve(X.T @ X + pen, X.T @ y)}


def predict(model, frame):
    return _design(frame, model["levels"]) @ model["beta"]


def to_mult(pred):
    """Predicted pnl% -> size multiplier in [MULT_MIN, MULT_MAX], quantised."""
    m = np.clip(1.0 + np.asarray(pred, float) / PNL_SCALE, MULT_MIN, MULT_MAX)
    return np.round(m / MULT_STEP) * MULT_STEP


# ---------------------------------------------------------------- evaluation
def walk_forward(d, cat_features=CAT_FEATURES, min_train=MIN_TRAIN, block=TEST_BLOCK):
    """Expanding-window OOS mults. Train rows must have closed before the test block opens."""
    mult = pd.Series(np.nan, index=d.index)
    folds, start = [], min_train
    while start < len(d):
        te = d.iloc[start:start + block]
        tr = d[d["exit_ts"] < te["entry_ts"].min()]
        if len(tr) >= min_train:
            mult.loc[te.index] = to_mult(predict(fit(tr, cat_features), te))
            delta = float((te["pnl_usd"] * (mult.loc[te.index] - 1)).sum())
            folds.append({"start": int(start), "n": len(te), "delta_usd": delta})
        start += block
    return mult, folds


def evaluate(d, cat_features=CAT_FEATURES, n_boot=2000, seed=7):
    mult, folds = walk_forward(d, cat_features)
    oos, m = d[mult.notna()], mult[mult.notna()]
    out = {"n_oos": int(len(oos)), "folds": folds, "baseline_usd": None, "model_usd": None,
           "delta_usd": None, "delta_p05": None, "positive_folds": None, "passed": False}
    if len(oos) < MIN_OOS:
        out["reason"] = f"INSUFFICIENT_OOS ({len(oos)} < {MIN_OOS})"
        return out
    contrib = (oos["pnl_usd"] * (m - 1)).to_numpy()
    out["baseline_usd"] = float(oos["pnl_usd"].sum())
    out["model_usd"] = float((oos["pnl_usd"] * m).sum())
    out["delta_usd"] = float(contrib.sum())
    # Resample whole pools: arms on one pool are not independent observations.
    uniq, inv = np.unique(oos["pool"].to_numpy(), return_inverse=True)
    per_pool = np.bincount(inv, weights=contrib)
    idx = np.random.default_rng(seed).integers(0, len(uniq), size=(n_boot, len(uniq)))
    out["delta_p05"] = float(np.percentile(per_pool[idx].sum(axis=1), 5))
    out["positive_folds"] = float(np.mean([f["delta_usd"] > 0 for f in folds]))
    out["passed"] = bool(out["delta_usd"] > 0 and out["delta_p05"] > 0 and out["positive_folds"] >= MIN_POSITIVE_FOLDS)
    out["reason"] = "OK" if out["passed"] else "NO_EDGE_OUT_OF_SAMPLE"
    return out


# ---------------------------------------------------------------- proposals
def _con(db_path):
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    con.executescript("""
    CREATE TABLE IF NOT EXISTS learner_proposals(
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, status TEXT, n_train INTEGER,
      gate_json TEXT, mults_json TEXT, parent_id INTEGER);
    CREATE TABLE IF NOT EXISTS learner_changes(
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, proposal_id INTEGER, cell TEXT,
      old REAL, new REAL, reason TEXT);
    CREATE TABLE IF NOT EXISTS learner_shadow(
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, proposal_id INTEGER, mint TEXT, arm TEXT,
      cell TEXT, proposed_mult REAL, applied_mult REAL, pnl_usd REAL);""")
    return con


def active_proposal(db_path=DEFAULT_DB):
    con = _con(db_path)
    try:
        r = con.execute("SELECT * FROM learner_proposals WHERE status='PROPOSED' ORDER BY id DESC LIMIT 1").fetchone()
        return dict(r) if r else None
    finally:
        con.close()


def propose(d, db_path=DEFAULT_DB, cat_features=CAT_FEATURES, now=None, **eval_kw):
    """Train, validate OOS and record a proposal. Never applies anything."""
    now = time.time() if now is None else now
    gate = evaluate(d, cat_features, **eval_kw)
    parent = active_proposal(db_path)
    prev = json.loads(parent["mults_json"]) if parent else {}
    if gate["passed"]:
        status = "PROPOSED"
        cells = ["|".join(c) for c in product(*[sorted(d[f].unique()) for f in cat_features])]
        frame = pd.DataFrame([dict(zip(cat_features, c.split("|"))) for c in cells])
        target = to_mult(predict(fit(d, cat_features), frame))
        # small step: never move a cell more than MAX_STEP_CHANGE from its parent value
        mults = {c: float(np.clip(t, prev.get(c, 1.0) - MAX_STEP_CHANGE, prev.get(c, 1.0) + MAX_STEP_CHANGE))
                 for c, t in zip(cells, target)}
    else:
        status = "INSUFFICIENT_DATA" if gate["reason"].startswith("INSUFFICIENT") else "NO_EDGE"
        mults = {}
    con = _con(db_path)
    try:
        pid = con.execute("INSERT INTO learner_proposals(ts,status,n_train,gate_json,mults_json,parent_id) VALUES(?,?,?,?,?,?)",
                          (now, status, len(d), json.dumps(gate), json.dumps(mults),
                           parent["id"] if parent else None)).lastrowid
        for c, new in mults.items():
            old = prev.get(c, 1.0)
            if abs(new - old) > 1e-9:
                con.execute("INSERT INTO learner_changes(ts,proposal_id,cell,old,new,reason) VALUES(?,?,?,?,?,?)",
                            (now, pid, c, old, new, "walk-forward gate passed"))
        con.commit()
    finally:
        con.close()
    return {"id": pid, "status": status, "gate": gate, "n_cells": len(mults)}


def rollback(db_path=DEFAULT_DB, reason="manual"):
    """Deactivate the current proposal; the previous PROPOSED one (if any) becomes active again."""
    cur = active_proposal(db_path)
    if not cur:
        return None
    con = _con(db_path)
    try:
        con.execute("UPDATE learner_proposals SET status='ROLLED_BACK' WHERE id=?", (cur["id"],))
        con.execute("INSERT INTO learner_changes(ts,proposal_id,cell,old,new,reason) VALUES(?,?,?,?,?,?)",
                    (time.time(), cur["id"], "*", None, None, f"rollback: {reason}"))
        con.commit()
    finally:
        con.close()
    return cur["id"]


# ---------------------------------------------------------------- shadow logging (bot hooks)
def log_shadow(mint, arm, liq, age_min, pc_m5, applied_mult=1.0, db_path=DEFAULT_DB):
    """Log proposed vs applied multiplier for one entry. Returns the proposed mult (caller must not use it)."""
    prop = active_proposal(db_path)
    cell = cell_key(arm, liq, age_min, pc_m5)
    proposed = json.loads(prop["mults_json"]).get(cell, 1.0) if prop else 1.0
    con = _con(db_path)
    try:
        con.execute("INSERT INTO learner_shadow(ts,proposal_id,mint,arm,cell,proposed_mult,applied_mult) VALUES(?,?,?,?,?,?,?)",
                    (time.time(), prop["id"] if prop else None, mint, arm, cell, proposed, applied_mult))
        con.commit()
    finally:
        con.close()
    return proposed


def label_shadow(mint, arm, pnl_usd, db_path=DEFAULT_DB):
    con = _con(db_path)
    try:
        con.execute("UPDATE learner_shadow SET pnl_usd=? WHERE id=(SELECT MAX(id) FROM learner_shadow "
                    "WHERE mint=? AND arm=? AND pnl_usd IS NULL)", (pnl_usd, mint, arm))
        con.commit()
    finally:
        con.close()


def shadow_report(db_path=DEFAULT_DB):
    """Realised (applied) vs hypothetical (proposed) PnL over labelled shadow rows."""
    con = _con(db_path)
    try:
        r = con.execute("SELECT COUNT(*), COALESCE(SUM(pnl_usd*applied_mult),0), COALESCE(SUM(pnl_usd*proposed_mult),0) "
                        "FROM learner_shadow WHERE pnl_usd IS NOT NULL AND proposal_id IS NOT NULL").fetchone()
    finally:
        con.close()
    return {"n": r[0], "applied_usd": r[1], "proposed_usd": r[2], "delta_usd": r[2] - r[1]}


if __name__ == "__main__":  # python -m ml.ml_base.strategy_learner trades.csv dex_memory.jsonl [db]
    import sys
    data = build_dataset(sys.argv[1], sys.argv[2])
    res = propose(data, sys.argv[3] if len(sys.argv) > 3 else DEFAULT_DB)
    g = {k: v for k, v in res["gate"].items() if k != "folds"}
    print(json.dumps({**g, "id": res["id"], "status": res["status"], "n": len(data)}, indent=1))
