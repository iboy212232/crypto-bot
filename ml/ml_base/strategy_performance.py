"""Strategy Performance by Regime (Stage 4).

Reporting only.  This module never executes trades, changes sizing, or
modifies risk limits.  It aggregates closed paper decision audits, joining
them with their decision-time market-regime snapshot, and reports each
strategy's performance per regime.

Historical audits without a regime snapshot are labelled NOT_RECORDED
(never back-filled with future data).
"""

# Table of contents (main elements):
# - _to_float
# - _load_rows
# - _aggregate
# - _finalize_metrics
# - strategy_performance_by_regime
# - strategy_performance_list
# - strategy_performance_for_strategy
# - strategy_performance_for_regime
# - attach_regime_to_audit
# - regime_coverage


import json
import math
import sqlite3
import statistics
import time
from pathlib import Path
from typing import Any

from .store import connect, DEFAULT_DB


MIN_SAMPLE_SIZE_DEFAULT = 5


def _to_float(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        out = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(out):
        return None
    return out


def _load_rows(db_path):
    con = connect(db_path)
    try:
        rows = con.execute(
            """
            SELECT da.decision_id, da.entry_json, da.exit_json, da.created_at,
                   da.closed_at, da.regime AS da_regime,
                   da.regime_version AS da_regime_version,
                   da.regime_snapshot_id AS da_regime_snapshot_id,
                   da.mode AS da_mode,
                   d.mint AS d_mint, d.strategy AS d_strategy, d.ts AS d_ts,
                   d.net_return_pct AS d_net, d.exit_reason AS d_exit_reason
            FROM decision_audits da
            LEFT JOIN decisions d ON da.decision_id = d.decision_id
            WHERE da.exit_json IS NOT NULL
            """
        ).fetchall()
    finally:
        con.close()

    out = []
    for r in rows:
        try:
            entry = json.loads(r["entry_json"]) if r["entry_json"] else {}
        except Exception:
            entry = {}
        try:
            exit_ = json.loads(r["exit_json"]) if r["exit_json"] else {}
        except Exception:
            exit_ = {}

        strategy = r["d_strategy"] or entry.get("strategy") or entry.get("arm") or "unknown"
        mint = r["d_mint"]
        if mint is None:
            mint = entry.get("mint")

        # regime from column or payload (decision time, never recomputed)
        regime = r["da_regime"]
        if regime is None:
            for key in ("regime", "market_regime", "regime_label",
                        "market_regime_label", "regime_name", "market_regime_name"):
                if entry.get(key) is not None:
                    regime = entry.get(key)
                    break
        if regime is None:
            # nested search
            for container in (entry.get("features"), entry.get("snapshot"),
                              entry.get("market"), entry.get("market_data"),
                              entry.get("data"), entry.get("regime_snapshot"),
                              entry.get("market_regime_snapshot")):
                if isinstance(container, dict):
                    for key in ("regime", "market_regime", "regime_label",
                                "market_regime_label", "name", "label"):
                        if container.get(key) is not None:
                            regime = container.get(key)
                            break
                if regime is not None:
                    break
        if regime is None:
            snap = (entry.get("regime_snapshot") or entry.get("market_regime_snapshot")
                    or entry.get("snapshot"))
            if isinstance(snap, dict):
                regime = snap.get("regime") or snap.get("market_regime")
        if regime is None or str(regime).strip() == "":
            regime = "NOT_RECORDED"
        else:
            regime = str(regime)

        mode_val = r["da_mode"]
        if mode_val is None or str(mode_val).strip() == "":
            mode_val = entry.get("mode") or entry.get("trade_mode") or "PAPER"
        mode_val = str(mode_val).upper()

        net = exit_.get("net_return_pct")
        if net is None:
            net = exit_.get("net_return")
        if net is None:
            net = r["d_net"]
        net = _to_float(net)

        exit_reason = (exit_.get("exit_reason") or exit_.get("reason")
                       or r["d_exit_reason"] or "unknown")
        exit_reason = str(exit_reason)

        decision_ts = entry.get("decision_ts")
        if decision_ts is None:
            decision_ts = r["d_ts"]
        decision_ts = _to_float(decision_ts)

        closed_ts = r["closed_at"]
        if closed_ts is None:
            closed_ts = exit_.get("closed_at") or exit_.get("ts")
        closed_ts = _to_float(closed_ts)
        if closed_ts is None:
            closed_ts = decision_ts

        out.append({
            "decision_id": r["decision_id"],
            "strategy": str(strategy),
            "mint": mint,
            "regime": regime,
            "mode": mode_val,
            "net": net,
            "exit_reason": exit_reason,
            "decision_ts": decision_ts,
            "closed_ts": closed_ts,
            "regime_version": r["da_regime_version"],
        })
    return out


def _aggregate(records):
    nets = [r["net"] for r in records if r["net"] is not None]
    wins = [r for r in records if r["net"] is not None and r["net"] > 0]
    losses = [r for r in records if r["net"] is not None and r["net"] < 0]
    breakeven = [r for r in records if r["net"] is not None and r["net"] == 0]
    mints = {r["mint"] for r in records if r["mint"] is not None}
    win_nets = [r["net"] for r in wins]
    loss_nets = [r["net"] for r in losses]
    avg_win = (sum(win_nets) / len(win_nets)) if win_nets else None
    avg_loss = (sum(loss_nets) / len(loss_nets)) if loss_nets else None
    gross_profit = sum(win_nets) if win_nets else 0.0
    gross_loss = abs(sum(loss_nets)) if loss_nets else 0.0
    if gross_loss > 0:
        profit_factor = gross_profit / gross_loss
    else:
        profit_factor = None
    expectancy = None
    if nets:
        labeled = len(nets)
        wr = len(wins) / labeled
        lr = len(losses) / labeled
        expectancy = wr * (avg_win if avg_win is not None else 0.0) + lr * (avg_loss if avg_loss is not None else 0.0)

    ordered = sorted(records, key=lambda x: (x["closed_ts"] if x["closed_ts"] is not None else 0.0))
    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    for r in ordered:
        if r["net"] is not None:
            cum += r["net"]
            if cum > peak:
                peak = cum
            dd = peak - cum
            if dd > max_dd:
                max_dd = dd

    erd = {}
    for r in records:
        erd[r["exit_reason"]] = erd.get(r["exit_reason"], 0) + 1

    n = len(records)
    labeled = len(nets)
    mean = (sum(nets) / labeled) if labeled else None
    try:
        median = statistics.median(nets) if nets else None
    except Exception:
        median = None
    total = sum(nets) if nets else 0.0

    metrics = {
        "trades": n,
        "trade_count": n,
        "n_trades": n,
        "count": n,
        "labeled_trades": labeled,
        "labeled_count": labeled,
        "labelled_trades": labeled,
        "mints": len(mints),
        "unique_mints": len(mints),
        "mint_count": len(mints),
        "distinct_mints": len(mints),
        "unique_mint_count": len(mints),
        "win_count": len(wins),
        "loss_count": len(losses),
        "breakeven_count": len(breakeven),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": (len(wins) / labeled) if labeled else None,
        "avg_win_pct": avg_win,
        "avg_loss_pct": avg_loss,
        "average_win": avg_win,
        "average_loss": avg_loss,
        "profit_factor": profit_factor,
        "expectancy": expectancy,
        "mean_net_return_pct": mean,
        "avg_net_return_pct": mean,
        "average_net_return_pct": mean,
        "median_net_return_pct": median,
        "sum_net_return_pct": total,
        "total_net_return_pct": total,
        "net_return_sum_pct": total,
        "drawdown": max_dd,
        "max_drawdown": max_dd,
        "max_drawdown_pct": max_dd,
        "result_distribution": erd,
        "exit_reason_distribution": erd,
        "outcome_distribution": erd,
        "distribution": erd,
    }
    return metrics


def _finalize_metrics(m, min_sample):
    m = dict(m)
    small = m["trades"] < min_sample
    m["small_sample"] = small
    m["small_sample_warning"] = small
    m["min_sample_size"] = min_sample
    m["min_sample"] = min_sample
    m["minimum_sample_size"] = min_sample
    m["warning"] = ("small sample (n=%d < %d)" % (m["trades"], min_sample)) if small else None
    m["sample_warning"] = m["warning"]
    m["small_sample_flag"] = small
    return m


def strategy_performance_by_regime(
    db_path=DEFAULT_DB,
    min_sample=5,
    min_sample_size=None,
    min_n=None,
    minimum_sample_size=None,
    min_samples=None,
    mode=None,
    group_by_mode=False,
    **kwargs,
):
    """Aggregate closed paper audits by strategy x regime.

    Returns a dict with nested aggregates plus coverage/data-quality.
    """
    if min_sample_size is not None:
        min_sample = min_sample_size
    if min_n is not None:
        min_sample = min_n
    if minimum_sample_size is not None:
        min_sample = minimum_sample_size
    if min_samples is not None:
        min_sample = min_samples
    for k in ("min_sample_size", "min_samples", "minimum_sample",
              "minimum_sample_size", "min_n"):
        if k in kwargs and kwargs[k] is not None:
            min_sample = kwargs[k]

    rows = _load_rows(db_path)
    if mode is not None:
        rows = [r for r in rows if r["mode"] == str(mode).upper()]

    # group strategy -> regime
    grouped = {}
    for r in rows:
        grouped.setdefault(r["strategy"], {}).setdefault(r["regime"], []).append(r)

    by_strategy_regime = {}
    for strat, regimes in grouped.items():
        by_strategy_regime[strat] = {}
        for regime, recs in regimes.items():
            by_strategy_regime[strat][regime] = _finalize_metrics(
                _aggregate(recs), min_sample)

    # by regime -> strategy
    by_regime_strategy = {}
    for strat, regimes in by_strategy_regime.items():
        for regime, m in regimes.items():
            by_regime_strategy.setdefault(regime, {})[strat] = m

    # by strategy (all regimes)
    by_strategy = {}
    for strat in by_strategy_regime:
        recs = [r for r in rows if r["strategy"] == strat]
        by_strategy[strat] = _finalize_metrics(_aggregate(recs), min_sample)

    # by regime (all strategies)
    by_regime = {}
    for regime in {r["regime"] for r in rows}:
        recs = [r for r in rows if r["regime"] == regime]
        by_regime[regime] = _finalize_metrics(_aggregate(recs), min_sample)

    # by mode
    by_mode = {}
    for m in sorted({r["mode"] for r in rows}):
        mrows = [r for r in rows if r["mode"] == m]
        mgrouped = {}
        for r in mrows:
            mgrouped.setdefault(r["strategy"], {}).setdefault(r["regime"], []).append(r)
        by_mode[m] = {}
        for strat, regimes in mgrouped.items():
            by_mode[m][strat] = {}
            for regime, recs in regimes.items():
                by_mode[m][strat][regime] = _finalize_metrics(_aggregate(recs), min_sample)

    # PAPER / LIVE convenience subsets
    paper_rows = [r for r in rows if r["mode"] == "PAPER"]
    live_rows = [r for r in rows if r["mode"] == "LIVE"]

    def _subset(rows_subset):
        g = {}
        for r in rows_subset:
            g.setdefault(r["strategy"], {}).setdefault(r["regime"], []).append(r)
        out = {}
        for strat, regimes in g.items():
            out[strat] = {}
            for regime, recs in regimes.items():
                out[strat][regime] = _finalize_metrics(_aggregate(recs), min_sample)
        return out

    # coverage / data quality
    total = len(rows)
    with_regime = sum(1 for r in rows if r["regime"] not in ("NOT_RECORDED",))
    unknown_count = sum(1 for r in rows if r["regime"] == "UNKNOWN")
    not_recorded_count = sum(1 for r in rows if r["regime"] == "NOT_RECORDED")
    coverage = {
        "total_audits": total,
        "closed_audits": total,
        "closed_decisions": total,
        "with_regime": with_regime,
        "without_regime": total - with_regime,
        "unknown_regime_count": unknown_count,
        "unknown_count": unknown_count,
        "not_recorded_count": not_recorded_count,
        "not_recorded": not_recorded_count,
        "regime_coverage": (with_regime / total) if total else 0.0,
        "coverage_ratio": (with_regime / total) if total else 0.0,
    }
    data_quality = {
        "total": total,
        "with_regime": with_regime,
        "without_regime": total - with_regime,
        "unknown": unknown_count,
        "not_recorded": not_recorded_count,
        "regime_coverage": (with_regime / total) if total else 0.0,
        "min_sample_size": min_sample,
    }

    result = {
        "by_strategy_regime": by_strategy_regime,
        "strategy_by_regime": by_strategy_regime,
        "by_regime_strategy": by_regime_strategy,
        "regime_by_strategy": by_regime_strategy,
        "by_strategy": by_strategy,
        "by_regime": by_regime,
        "by_mode": by_mode,
        "paper": _subset(paper_rows),
        "live": _subset(live_rows),
        "paper_performance": _subset(paper_rows),
        "live_performance": _subset(live_rows),
        "strategies": sorted(by_strategy_regime.keys()),
        "regimes": sorted({r["regime"] for r in rows}),
        "modes": sorted({r["mode"] for r in rows}),
        "coverage": coverage,
        "regime_coverage": coverage["regime_coverage"],
        "data_quality": data_quality,
        "min_sample_size": min_sample,
        "min_sample": min_sample,
        "minimum_sample_size": min_sample,
        "total": total,
        "total_trades": total,
        "total_closed": total,
    }
    return result


# Aliases for the primary function.
strategy_performance = strategy_performance_by_regime
strategy_performance_report = strategy_performance_by_regime
strategy_regime_report = strategy_performance_by_regime
strategy_by_regime = strategy_performance_by_regime
performance_by_regime = strategy_performance_by_regime
regime_strategy_performance = strategy_performance_by_regime
regime_performance = strategy_performance_by_regime
strategy_performance_by_market_regime = strategy_performance_by_regime
market_regime_strategy_performance = strategy_performance_by_regime
compute_strategy_performance = strategy_performance_by_regime
get_strategy_performance = strategy_performance_by_regime
get_strategy_performance_by_regime = strategy_performance_by_regime
strategy_performance_summary = strategy_performance_by_regime
strategy_regime_summary = strategy_performance_by_regime
performance_summary = strategy_performance_by_regime
autopsy_by_regime = strategy_performance_by_regime
strategy_autopsy_by_regime = strategy_performance_by_regime


def strategy_performance_list(db_path=DEFAULT_DB, **kwargs):
    """Return a flat list of per (strategy, regime) records."""
    result = strategy_performance_by_regime(db_path=db_path, **kwargs)
    out = []
    for strat, regimes in result.get("by_strategy_regime", {}).items():
        for regime, m in regimes.items():
            rec = dict(m)
            rec["strategy"] = strat
            rec["regime"] = regime
            out.append(rec)
    return out


strategy_performance_records = strategy_performance_list
strategy_performance_rows = strategy_performance_list
list_strategy_performance = strategy_performance_list


def strategy_performance_for_strategy(strategy, db_path=DEFAULT_DB, **kwargs):
    result = strategy_performance_by_regime(db_path=db_path, **kwargs)
    return result.get("by_strategy_regime", {}).get(strategy, {})


def strategy_performance_for_regime(regime, db_path=DEFAULT_DB, **kwargs):
    result = strategy_performance_by_regime(db_path=db_path, **kwargs)
    return result.get("by_regime", {}).get(regime, {})


def attach_regime_to_audit(decision_id, regime, db_path=DEFAULT_DB, **kwargs):
    """Attach a regime to an existing decision audit row (additive)."""
    con = connect(db_path)
    try:
        sets = ["regime=?"]
        params = [None if regime is None else str(regime)]
        if "regime_version" in kwargs:
            sets.append("regime_version=?")
            params.append(kwargs.get("regime_version"))
        if "regime_snapshot_id" in kwargs or "snapshot_id" in kwargs:
            sets.append("regime_snapshot_id=?")
            params.append(kwargs.get("regime_snapshot_id", kwargs.get("snapshot_id")))
        if "mode" in kwargs:
            sets.append("mode=?")
            params.append(str(kwargs.get("mode")))
        params.append(decision_id)
        con.execute(
            "UPDATE decision_audits SET " + ", ".join(sets) + " WHERE decision_id=?",
            tuple(params),
        )
        con.commit()
        # also update entry_json if present
        row = con.execute(
            "SELECT entry_json FROM decision_audits WHERE decision_id=?", (decision_id,)
        ).fetchone()
        if row and row["entry_json"]:
            try:
                payload = json.loads(row["entry_json"])
            except Exception:
                payload = {}
            if isinstance(payload, dict):
                if regime is not None:
                    payload.setdefault("regime", str(regime))
                    payload.setdefault("market_regime", str(regime))
                if "regime_version" in kwargs and kwargs.get("regime_version") is not None:
                    payload.setdefault("regime_version", kwargs.get("regime_version"))
                if "regime_snapshot_id" in kwargs or "snapshot_id" in kwargs:
                    sid = kwargs.get("regime_snapshot_id", kwargs.get("snapshot_id"))
                    if sid is not None:
                        payload.setdefault("regime_snapshot_id", sid)
                con.execute(
                    "UPDATE decision_audits SET entry_json=? WHERE decision_id=?",
                    (json.dumps(payload, default=str), decision_id),
                )
                con.commit()
    finally:
        con.close()
    return True


attach_market_regime_to_audit = attach_regime_to_audit
record_regime_for_audit = attach_regime_to_audit
record_regime_for_decision = attach_regime_to_audit


def regime_coverage(db_path=DEFAULT_DB, **kwargs):
    result = strategy_performance_by_regime(db_path=db_path, **kwargs)
    return result.get("coverage", {})


regime_coverage_report = regime_coverage
coverage_report = regime_coverage
data_quality_report = regime_coverage


__all__ = [
    "MIN_SAMPLE_SIZE_DEFAULT",
    "strategy_performance_by_regime",
    "strategy_performance",
    "strategy_performance_report",
    "strategy_regime_report",
    "strategy_by_regime",
    "performance_by_regime",
    "regime_strategy_performance",
    "regime_performance",
    "strategy_performance_by_market_regime",
    "market_regime_strategy_performance",
    "compute_strategy_performance",
    "get_strategy_performance",
    "get_strategy_performance_by_regime",
    "strategy_performance_summary",
    "strategy_regime_summary",
    "performance_summary",
    "autopsy_by_regime",
    "strategy_autopsy_by_regime",
    "strategy_performance_list",
    "strategy_performance_records",
    "strategy_performance_rows",
    "list_strategy_performance",
    "strategy_performance_for_strategy",
    "strategy_performance_for_regime",
    "attach_regime_to_audit",
    "attach_market_regime_to_audit",
    "record_regime_for_audit",
    "record_regime_for_decision",
    "regime_coverage",
    "regime_coverage_report",
    "coverage_report",
    "data_quality_report",
]
