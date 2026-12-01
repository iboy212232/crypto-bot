"""SQLite event store for decision snapshots and later trade outcomes."""

# Spis treści (główne elementy):
# - connect
# - record_decision
# - label_outcome
# - record_shadow_prediction
# - _audit_json
# - record_entry_audit
# - _is_int
# - record_exit_audit
# - autopsy_summary
# - shadow_metrics
# - claim_training_attempt
# - record_rejection


import json, math, sqlite3, uuid, time
from pathlib import Path
from .schema import validate_features, SCHEMA_VERSION
from .db import connect as _shared_connect, DEFAULT_DB

def connect(db_path=DEFAULT_DB):
    return _shared_connect(db_path)
# Schema initialization now lives in ml/ml_base/db.py.

def record_decision(mint: str, features: dict, ts=None, db_path=DEFAULT_DB) -> str:
    """Call once at decision time, before entry/outcome is known."""
    if not mint or not str(mint).strip():
        raise ValueError("mint is required")
    clean = validate_features(features)
    decision_id = str(uuid.uuid4())
    now = float(ts if ts is not None else time.time())
    con = connect(db_path)
    try:
        con.execute(
            "INSERT INTO decisions(decision_id,ts,mint,strategy,schema_version,features_json) VALUES(?,?,?,?,?,?)",
            (decision_id, now, str(mint), clean["strategy"], SCHEMA_VERSION,
             json.dumps(clean, allow_nan=False))
        )
        con.commit()
    finally:
        con.close()
    return decision_id

def label_outcome(decision_id: str, net_return_pct: float, exit_reason: str,
                  labelled_at=None, db_path=DEFAULT_DB):
    """Call only after the paper position is fully closed and reconciled."""
    value = float(net_return_pct)
    if not (-100.0 <= value <= 10000.0):
        raise ValueError("net_return_pct outside sanity bounds")
    con = connect(db_path)
    try:
        cur = con.execute(
            """UPDATE decisions SET labelled_at=?, net_return_pct=?, exit_reason=?
               WHERE decision_id=? AND labelled_at IS NULL""",
            (float(labelled_at if labelled_at is not None else time.time()),
             value, str(exit_reason), decision_id)
        )
        con.commit()
        if cur.rowcount != 1:
            raise ValueError("Unknown decision_id or outcome already labelled")
    finally:
        con.close()


def record_shadow_prediction(decision_id: str, candidate_id: str,
                              estimated_return_pct: float, db_path=DEFAULT_DB,
                              model_id=None, model_version=None, schema_version=None,
                              regime=None, uncertainty=None, probability_positive=None,
                              prediction_timestamp=None, **kwargs):
    """Store one research-only candidate prediction (additive, lineage)."""
    estimate = float(estimated_return_pct)
    if not math.isfinite(estimate):
        raise ValueError("estimated_return_pct must be finite")
    if not candidate_id or not str(candidate_id).strip():
        raise ValueError("candidate_id is required")
    ts = float(prediction_timestamp if prediction_timestamp is not None else time.time())
    con = connect(db_path)
    try:
        if not con.execute(
            "SELECT 1 FROM decisions WHERE decision_id=?", (decision_id,)
        ).fetchone():
            raise ValueError("Unknown decision_id")
        for stmt in (
            "ALTER TABLE shadow_predictions ADD COLUMN model_id TEXT",
            "ALTER TABLE shadow_predictions ADD COLUMN model_version TEXT",
            "ALTER TABLE shadow_predictions ADD COLUMN schema_version INTEGER",
            "ALTER TABLE shadow_predictions ADD COLUMN regime TEXT",
            "ALTER TABLE shadow_predictions ADD COLUMN uncertainty REAL",
            "ALTER TABLE shadow_predictions ADD COLUMN probability_positive REAL",
            "ALTER TABLE shadow_predictions ADD COLUMN prediction_timestamp REAL",
        ):
            try:
                con.execute(stmt)
            except Exception:
                pass
        try:
            con.execute(
                """INSERT INTO shadow_predictions
                   (decision_id, candidate_id, estimated_return_pct, model_id, model_version,
                    schema_version, regime, uncertainty, probability_positive, prediction_timestamp)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (decision_id, str(candidate_id), estimate,
                 None if model_id is None else str(model_id),
                 None if model_version is None else str(model_version),
                 None if schema_version is None else int(schema_version),
                 None if regime is None else str(regime),
                 None if uncertainty is None else float(uncertainty),
                 None if probability_positive is None else float(probability_positive),
                 ts),
            )
            con.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError("Shadow prediction already exists for decision") from exc
    finally:
        con.close()


def _audit_json(payload: dict) -> str:
    if not isinstance(payload, dict):
        raise ValueError("audit payload must be an object")
    try:
        return json.dumps(payload, allow_nan=False, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"audit payload must contain finite JSON values: {exc}") from exc


def record_entry_audit(
    decision_id: str,
    payload: dict,
    db_path=DEFAULT_DB,
    regime=None,
    market_regime=None,
    regime_version=None,
    regime_snapshot=None,
    regime_snapshot_id=None,
    mode=None,
    **kwargs,
):
    """Persist an immutable paper-entry context, separate from ML features.

    Stage 4: optionally attach a market-regime snapshot (additive).  The regime
    may be passed explicitly or embedded in *payload* under any of the common
    keys (regime, market_regime, regime_label, ...).  Historical rows without
    a regime remain NULL / NOT_RECORDED.
    """
    payload = dict(payload or {})
    # Extract regime from payload if not provided explicitly.
    if regime is None:
        for key in ("regime", "market_regime", "regime_label", "market_regime_label",
                    "regime_name", "market_regime_name"):
            if key in payload and payload.get(key) is not None:
                regime = payload.get(key)
                break
    if market_regime is not None and regime is None:
        regime = market_regime
    if regime_version is None:
        for key in ("regime_version", "market_regime_version"):
            if key in payload and payload.get(key) is not None:
                regime_version = payload.get(key)
                break
    if regime_snapshot_id is None:
        for key in ("regime_snapshot_id", "market_regime_snapshot_id", "snapshot_id"):
            if key in payload and payload.get(key) is not None:
                regime_snapshot_id = payload.get(key)
                break
    # If a snapshot object/dict was passed, extract from it.
    snap = regime_snapshot
    if snap is None:
        for key in ("regime_snapshot", "market_regime_snapshot", "snapshot"):
            if key in payload and payload.get(key) is not None:
                snap = payload.get(key)
                break
    if snap is not None:
        if isinstance(snap, dict):
            if regime is None:
                regime = snap.get("regime") or snap.get("market_regime")
            if regime_version is None:
                regime_version = snap.get("regime_version") or snap.get("version")
            if regime_snapshot_id is None:
                regime_snapshot_id = snap.get("snapshot_id") or snap.get("id")
        else:
            if regime is None and hasattr(snap, "regime"):
                regime = getattr(snap, "regime", None)
            if regime_version is None and hasattr(snap, "regime_version"):
                regime_version = getattr(snap, "regime_version", None)
            if regime_snapshot_id is None and hasattr(snap, "snapshot_id"):
                regime_snapshot_id = getattr(snap, "snapshot_id", None)
    if mode is None:
        for key in ("mode", "trade_mode", "paper_live"):
            if key in payload and payload.get(key) is not None:
                mode = payload.get(key)
                break
    if mode is None:
        mode = "PAPER"

    # Persist regime into payload as well (additive, non-destructive).
    if regime is not None:
        payload.setdefault("regime", regime)
        payload.setdefault("market_regime", regime)
    if regime_version is not None:
        payload.setdefault("regime_version", regime_version)
    if regime_snapshot_id is not None:
        payload.setdefault("regime_snapshot_id", regime_snapshot_id)
    payload.setdefault("mode", mode)

    encoded = _audit_json(payload)
    con = connect(db_path)
    try:
        if not con.execute(
            "SELECT 1 FROM decisions WHERE decision_id=?", (decision_id,)
        ).fetchone():
            raise ValueError("Unknown decision_id")
        try:
            con.execute(
                "INSERT INTO decision_audits(decision_id,entry_json,created_at,regime,regime_version,regime_snapshot_id,mode) "
                "VALUES(?,?,?,?,?,?,?)",
                (decision_id, encoded, time.time(),
                 None if regime is None else str(regime),
                 None if regime_version is None else int(regime_version) if _is_int(regime_version) else regime_version,
                 None if regime_snapshot_id is None else str(regime_snapshot_id),
                 str(mode)),
            )
            con.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError("Entry audit already exists for decision") from exc
    finally:
        con.close()


def _is_int(v):
    try:
        int(v)
        return True
    except (TypeError, ValueError):
        return False


def record_exit_audit(decision_id: str, payload: dict, db_path=DEFAULT_DB):
    """Attach one finalized paper-exit context to its entry audit."""
    encoded = _audit_json(payload)
    con = connect(db_path)
    try:
        cur = con.execute(
            "UPDATE decision_audits SET exit_json=?,closed_at=? "
            "WHERE decision_id=? AND exit_json IS NULL",
            (encoded, time.time(), decision_id),
        )
        con.commit()
        if cur.rowcount != 1:
            raise ValueError("Unknown decision audit or exit audit already recorded")
    finally:
        con.close()


def autopsy_summary(db_path=DEFAULT_DB):
    """Summarize closed paper decisions by observed pool condition and exit."""
    con = connect(db_path)
    try:
        rows = con.execute(
            "SELECT entry_json,exit_json FROM decision_audits WHERE exit_json IS NOT NULL"
        ).fetchall()
    finally:
        con.close()
    summary = {"closed_decisions": len(rows), "by_pool_condition": {}, "by_exit_reason": {}}
    for row in rows:
        entry, exit_ = json.loads(row["entry_json"]), json.loads(row["exit_json"])
        net = exit_.get("net_return_pct")
        for group, key in (("by_pool_condition", "pool_condition"),
                           ("by_exit_reason", "exit_reason")):
            label = str((entry if group == "by_pool_condition" else exit_).get(key) or "unknown")
            item = summary[group].setdefault(
                label, {"trades": 0, "labeled_trades": 0, "net_return_sum_pct": 0.0}
            )
            item["trades"] += 1
            if net is not None:
                item["labeled_trades"] += 1
                item["net_return_sum_pct"] += float(net)
    for group in (summary["by_pool_condition"], summary["by_exit_reason"]):
        for item in group.values():
            item["mean_net_return_pct"] = (
                item["net_return_sum_pct"] / item["labeled_trades"]
                if item["labeled_trades"] else None
            )
            del item["net_return_sum_pct"]
    return summary


def shadow_metrics(db_path=DEFAULT_DB):
    """Summarize shadow estimates against outcomes once decisions are labeled."""
    con = connect(db_path)
    try:
        rows = con.execute(
            """SELECT p.candidate_id,p.estimated_return_pct,d.net_return_pct,
                      p.uncertainty,p.probability_positive,p.model_id,p.regime
               FROM shadow_predictions p JOIN decisions d USING(decision_id)
               ORDER BY p.candidate_id"""
        ).fetchall()
    finally:
        con.close()
    candidates = {}
    for row in rows:
        item = candidates.setdefault(row["candidate_id"], {
            "predictions": 0, "labeled_predictions": 0, "absolute_error_sum": 0.0,
            "uncertainty_sum": 0.0, "uncertainty_count": 0,
            "probability_positive_sum": 0.0, "probability_positive_count": 0,
        })
        item["predictions"] += 1
        if row["net_return_pct"] is not None:
            item["labeled_predictions"] += 1
            item["absolute_error_sum"] += abs(
                row["estimated_return_pct"] - row["net_return_pct"]
            )
        if row["uncertainty"] is not None:
            item["uncertainty_sum"] += float(row["uncertainty"])
            item["uncertainty_count"] += 1
        if row["probability_positive"] is not None:
            item["probability_positive_sum"] += float(row["probability_positive"])
            item["probability_positive_count"] += 1
    for item in candidates.values():
        count = item.pop("labeled_predictions")
        error_sum = item.pop("absolute_error_sum")
        uc = item.pop("uncertainty_count")
        us = item.pop("uncertainty_sum")
        pc = item.pop("probability_positive_count")
        ps = item.pop("probability_positive_sum")
        item["labeled_predictions"] = count
        item["mae"] = error_sum / count if count else None
        item["mean_uncertainty"] = (us / uc) if uc else None
        item["mean_probability_positive"] = (ps / pc) if pc else None
    labeled = [row for row in rows if row["net_return_pct"] is not None]
    return {
        "predictions": len(rows),
        "labeled_predictions": len(labeled),
        "mae": (sum(abs(r["estimated_return_pct"] - r["net_return_pct"])
                     for r in labeled) / len(labeled)) if labeled else None,
        "by_candidate": candidates,
    }


def claim_training_attempt(row_count: int, db_path=DEFAULT_DB, cadence=10) -> bool:
    """Atomically reserve a training attempt at the initial gate and each cadence."""
    con = connect(db_path)
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT state_value FROM learning_state WHERE state_key='last_attempt_rows'"
        ).fetchone()
        last = int(row[0]) if row else None
        if last is not None and row_count < last + cadence:
            con.rollback()
            return False
        con.execute(
            "INSERT INTO learning_state(state_key,state_value) VALUES('last_attempt_rows',?) "
            "ON CONFLICT(state_key) DO UPDATE SET state_value=excluded.state_value",
            (str(int(row_count)),),
        )
        con.commit()
        return True
    finally:
        con.close()


# Rejection Analytics (Stage 1) — additive recording, no existing data modified
REJECTION_REASON_CODES = (
    "RISK_FLAG",
    "SELLABILITY_FAILED",
    "PROVIDER_UNAVAILABLE",
    "MISSING_DATA",
    "LIQUIDITY_TOO_LOW",
    "HOLDER_CONCENTRATION",
    "MINT_AUTHORITY",
    "FREEZE_AUTHORITY",
    "TOKEN_EXTENSION_RISK",
    "OTHER",
)


def record_rejection(
    mint: str,
    pool: str | None,
    source: str,
    stage: str,
    reason_code: str,
    reason_text: str,
    provider: str | None,
    metadata: dict | None,
    db_path=DEFAULT_DB,
) -> str:
    """Record a rejection event in the rejections table.

    Returns the generated rejection_id.
    """
    import uuid, time

    rejection_id = str(uuid.uuid4())
    detected_at = time.time()
    con = connect(db_path)
    try:
        con.execute(
            """
            INSERT INTO rejections
                (rejection_id, mint, pool, detected_at, source, stage,
                 reason_code, reason_text, provider, metadata_json,
                 dedup_key, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rejection_id,
                mint,
                pool,
                detected_at,
                source,
                stage,
                reason_code,
                reason_text,
                provider,
                None if metadata is None else json.dumps(metadata),
                f"{source}:{mint}:{reason_code}",
                detected_at,
            ),
        )
        con.commit()
    finally:
        con.close()
    return rejection_id


def rejections_summary(db_path=DEFAULT_DB, period: int | None = None) -> dict:
    """Return a summary of recorded rejections.

    If *period* is given (seconds), only include rejections from the last
    *period* seconds.
    """
    import json, time
    con = connect(db_path)
    cur = con.cursor()
    sql = "SELECT reason_code, COUNT(*) AS cnt FROM rejections GROUP BY reason_code"
    where = ""
    params = ()
    if period is not None:
        cutoff = time.time() - period
        where = " WHERE detected_at > ?"
        params = (cutoff,)
        sql = f"SELECT reason_code, COUNT(*) AS cnt FROM rejections{where} GROUP BY reason_code"
    cur.execute(sql, params)
    by_code = {row[0]: row[1] for row in cur.fetchall()}
    sql2 = "SELECT source, COUNT(*) AS cnt FROM rejections GROUP BY source"
    where2 = ""
    params2 = ()
    if period is not None:
        where2 = " WHERE detected_at > ?"
        params2 = (cutoff,)
        sql2 = f"SELECT source, COUNT(*) AS cnt FROM rejections{where2} GROUP BY source"
    cur.execute(sql2, params2)
    by_source = {row[0]: row[1] for row in cur.fetchall()}
    sql3 = "SELECT provider, COUNT(*) AS cnt FROM rejections GROUP BY provider"
    where3 = ""
    params3 = ()
    if period is not None:
        where3 = " WHERE detected_at > ?"
        params3 = (cutoff,)
        sql3 = f"SELECT provider, COUNT(*) AS cnt FROM rejections{where3} GROUP BY provider"
    cur.execute(sql3, params3)
    by_provider = {row[0]: row[1] for row in cur.fetchall()}
    total = sum(by_code.values()) if by_code else 0
    unavail = by_provider.get("PROVIDER_UNAVAILABLE", 0)
    confirmed_risk = by_code.get("RISK_FLAG", 0)
    missing_data = by_code.get("MISSING_DATA", 0)
    result = {
        "total": total,
        "by_code": by_code,
        "by_source": by_source,
        "by_provider": by_provider,
        "unavail_count": unavail,
        "confirmed_risk_count": confirmed_risk,
        "missing_data_count": missing_data,
        "ratio_confirmed_risk_to_unavail": (confirmed_risk / unavail) if unavail else None,
        "ratio_missing_data_to_total": (missing_data / total) if total else None,
    }
    con.close()
    return result


# ---------------------------------------------------------------------------
# Stage 1 (Etap 1): Strategy Contract — manifests & signals
# ---------------------------------------------------------------------------

def record_strategy_manifest(manifest, db_path=DEFAULT_DB):
    """Persist a StrategyManifest (versioned). Returns manifest row id."""
    if hasattr(manifest, "to_dict"):
        d = manifest.to_dict()
    else:
        d = dict(manifest or {})
    import uuid, time
    manifest_id = str(uuid.uuid4())
    now = time.time()
    version, body = int(d.get("version", 1) or 1), json.dumps(d, default=str)
    con = connect(db_path)
    try:
        row = con.execute(
            """SELECT manifest_id FROM strategy_manifests
               WHERE strategy_id=? AND version=? AND manifest_json=? LIMIT 1""",
            (str(d.get("strategy_id")), version, body),
        ).fetchone()
        if row is not None:
            return row[0]
        con.execute(
            """INSERT INTO strategy_manifests
               (manifest_id, strategy_id, version, status, manifest_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (manifest_id, str(d.get("strategy_id")), version,
             str(d.get("status", "active")), body, now, now),
        )
        con.commit()
    finally:
        con.close()
    return manifest_id


def get_strategy_manifest(strategy_id, version=None, db_path=DEFAULT_DB):
    con = connect(db_path)
    try:
        if version is None:
            row = con.execute(
                "SELECT * FROM strategy_manifests WHERE strategy_id=? ORDER BY version DESC, created_at DESC LIMIT 1",
                (str(strategy_id),),
            ).fetchone()
        else:
            row = con.execute(
                "SELECT * FROM strategy_manifests WHERE strategy_id=? AND version=? LIMIT 1",
                (str(strategy_id), int(version)),
            ).fetchone()
        if row is None:
            return None
        out = dict(row)
        try:
            out["manifest"] = json.loads(out.get("manifest_json") or "{}")
        except Exception:
            out["manifest"] = {}
        return out
    finally:
        con.close()


def list_strategy_manifests(db_path=DEFAULT_DB, status=None):
    con = connect(db_path)
    try:
        if status is None:
            rows = con.execute(
                "SELECT * FROM strategy_manifests ORDER BY strategy_id, version"
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM strategy_manifests WHERE status=? ORDER BY strategy_id, version",
                (str(status),),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["manifest"] = json.loads(d.get("manifest_json") or "{}")
            except Exception:
                d["manifest"] = {}
            out.append(d)
        return out
    finally:
        con.close()


def record_strategy_signal(signal, db_path=DEFAULT_DB):
    """Persist a StrategySignal. Returns signal_id."""
    if hasattr(signal, "to_dict"):
        d = signal.to_dict()
    else:
        d = dict(signal or {})
    import uuid, time
    signal_id = str(uuid.uuid4())
    now = time.time()
    ts = d.get("timestamp", now)
    try:
        ts = float(ts)
    except (TypeError, ValueError):
        ts = now
    con = connect(db_path)
    try:
        con.execute(
            """INSERT INTO strategy_signals
               (signal_id, strategy_id, version, asset, mint, pool, direction,
                timestamp, expires_at, confidence, reasons_json, reason_codes_json,
                entry_levels_json, exit_levels_json, recommended_risk, snapshot_id,
                metadata_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (signal_id, str(d.get("strategy_id")), int(d.get("version", 1) or 1),
             d.get("asset"), d.get("mint"), d.get("pool"),
             str(d.get("direction", "NO_SIGNAL")), ts,
             None if d.get("expires_at") is None else float(d.get("expires_at")),
             None if d.get("confidence") is None else float(d.get("confidence")),
             json.dumps(d.get("reasons") or []),
             json.dumps(d.get("reason_codes") or []),
             json.dumps(d.get("entry_levels") or {}, default=str),
             json.dumps(d.get("exit_levels") or {}, default=str),
             None if d.get("recommended_risk") is None else float(d.get("recommended_risk")),
             d.get("snapshot_id"),
             json.dumps(d.get("metadata") or {}, default=str), now),
        )
        con.commit()
    finally:
        con.close()
    return signal_id


def list_strategy_signals(db_path=DEFAULT_DB, strategy_id=None, limit=100):
    con = connect(db_path)
    try:
        if strategy_id is None:
            rows = con.execute(
                "SELECT * FROM strategy_signals ORDER BY timestamp DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM strategy_signals WHERE strategy_id=? ORDER BY timestamp DESC LIMIT ?",
                (str(strategy_id), int(limit)),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for key in ("reasons_json", "reason_codes_json", "entry_levels_json",
                        "exit_levels_json", "metadata_json"):
                try:
                    d[key] = json.loads(d.get(key) or ("[]" if key.endswith("reasons_json") or key.endswith("reason_codes_json") else "{}"))
                except Exception:
                    pass
            out.append(d)
        return out
    finally:
        con.close()


# ---------------------------------------------------------------------------
# Stage 4: Strategy Performance by Regime (reporting only, delegates to module)
# ---------------------------------------------------------------------------
def _sp():
    from . import strategy_performance as _m
    return _m


def strategy_performance_by_regime(*a, **k):
    return _sp().strategy_performance_by_regime(*a, **k)


strategy_performance = strategy_performance_by_regime
strategy_performance_report = strategy_performance_by_regime
strategy_regime_report = strategy_performance_by_regime
strategy_by_regime = strategy_performance_by_regime
performance_by_regime = strategy_performance_by_regime
regime_strategy_performance = strategy_performance_by_regime
regime_performance = strategy_performance_by_regime
strategy_performance_summary = strategy_performance_by_regime
strategy_regime_summary = strategy_performance_by_regime
performance_summary = strategy_performance_by_regime
autopsy_by_regime = strategy_performance_by_regime
strategy_autopsy_by_regime = strategy_performance_by_regime
compute_strategy_performance = strategy_performance_by_regime
get_strategy_performance = strategy_performance_by_regime
get_strategy_performance_by_regime = strategy_performance_by_regime


def strategy_performance_list(*a, **k):
    return _sp().strategy_performance_list(*a, **k)


strategy_performance_records = strategy_performance_list
strategy_performance_rows = strategy_performance_list
list_strategy_performance = strategy_performance_list


def attach_regime_to_audit(*a, **k):
    return _sp().attach_regime_to_audit(*a, **k)


attach_market_regime_to_audit = attach_regime_to_audit
record_regime_for_audit = attach_regime_to_audit
record_regime_for_decision = attach_regime_to_audit


def regime_coverage(*a, **k):
    return _sp().regime_coverage(*a, **k)


# ---------------------------------------------------------------------------
# Stage 6: Extended ML evaluation / champion-challenger (reporting only)
# ---------------------------------------------------------------------------
def _ev():
    from . import evaluation as _m
    return _m


def evaluate(*a, **k):
    return _ev().evaluate(*a, **k)


evaluation = evaluate
evaluate_candidate = evaluate
evaluate_model = evaluate
champion_challenger = evaluate
champion_challenger_report = evaluate
run_evaluation = evaluate
evaluation_report = evaluate


def evaluation_summary(*a, **k):
    return _ev().evaluation_summary(*a, **k)


evaluation_status = evaluation_summary
get_evaluation_summary = evaluation_summary


def list_evaluations(*a, **k):
    return _ev().list_evaluations(*a, **k)


def record_evaluation(*a, **k):
    return _ev().record_evaluation(*a, **k)


def calibration_metrics(*a, **k):
    return _ev().calibration_metrics(*a, **k)


def stability_metrics(*a, **k):
    return _ev().stability_metrics(*a, **k)


def drift_metrics(*a, **k):
    return _ev().drift_metrics(*a, **k)


def sample_metrics(*a, **k):
    return _ev().sample_metrics(*a, **k)


regime_coverage_report = regime_coverage
coverage_report = regime_coverage
data_quality_report = regime_coverage
