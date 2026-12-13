"""Best-effort shadow prediction and gated research-candidate training."""

# Spis treści (główne elementy):
# - readiness
# - on_paper_decision
# - _train_candidate
# - on_paper_outcome


import logging
import os
from datetime import datetime, timezone
from threading import Thread

from .predict import latest_candidate, predict_candidate
from .schema import SCHEMA_VERSION
from .store import (
    DEFAULT_DB,
    claim_training_attempt,
    connect,
    record_shadow_prediction,
)
from .train import DEFAULT_MODEL_DIR, MIN_MINTS, MIN_ROWS, train

log = logging.getLogger("ml.shadow")
TRAIN_CADENCE = 10


def readiness(db_path=DEFAULT_DB):
    """Return labeled-data counts and the remaining row/mint requirements."""
    con = connect(db_path)
    try:
        row = con.execute(
            """SELECT COUNT(*), COUNT(DISTINCT mint) FROM decisions
               WHERE labelled_at IS NOT NULL AND schema_version=?""",
            (SCHEMA_VERSION,),
        ).fetchone()
    finally:
        con.close()
    rows, mints = int(row[0]), int(row[1])
    return {
        "labeled_rows": rows,
        "labeled_mints": mints,
        "rows_needed": max(0, MIN_ROWS - rows),
        "mints_needed": max(0, MIN_MINTS - mints),
        "ready": rows >= MIN_ROWS and mints >= MIN_MINTS,
    }


def on_paper_decision(decision_id: str, features: dict, db_path=DEFAULT_DB,
                      model_dir=None, regime=None):
    """Record a candidate estimate without granting it trading authority."""
    candidate = latest_candidate(model_dir or DEFAULT_MODEL_DIR)
    if candidate is None:
        return None
    path, candidate_id = candidate
    result = predict_candidate(path, features, regime=regime)
    record_shadow_prediction(
        decision_id, candidate_id, result["estimated_net_return_pct"], db_path,
        model_id=result.get("model_id"), model_version=result.get("model_version"),
        schema_version=result.get("schema_version"), regime=result.get("regime"),
        uncertainty=result.get("uncertainty"),
        probability_positive=result.get("probability_positive"),
        prediction_timestamp=result.get("prediction_timestamp"),
    )
    return result


def _train_since():
    """ML_TRAIN_SINCE=YYYY-MM-DD (UTC): ignore older rows, e.g. from before the paper-price fixes."""
    v = (os.getenv("ML_TRAIN_SINCE") or "").strip()
    return datetime.strptime(v, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() if v else None


def _train_candidate(db_path, output_dir):
    try:
        report = train(db_path, output_dir, since_ts=_train_since())
        log.info("shadow ML candidate ready: %s", report)
    except Exception:
        log.exception("shadow ML candidate training failed; trading is unaffected")


def on_paper_outcome(decision_id: str, db_path=DEFAULT_DB, output_dir=None):
    """Queue candidate training after paper labels, only when data gates pass."""
    con = connect(db_path)
    try:
        row = con.execute(
            "SELECT labelled_at FROM decisions WHERE decision_id=?", (decision_id,)
        ).fetchone()
    finally:
        con.close()
    if row is None or row["labelled_at"] is None:
        return None

    status = readiness(db_path)
    if not status["ready"]:
        return {**status, "training": "waiting_for_data"}
    if not claim_training_attempt(status["labeled_rows"], db_path, TRAIN_CADENCE):
        return {**status, "training": "waiting_for_next_checkpoint"}

    worker = Thread(
        target=_train_candidate,
        args=(db_path, output_dir or DEFAULT_MODEL_DIR),
        name="ml-candidate-training",
        daemon=True,
    )
    worker.start()
    return {**status, "training": "queued"}
