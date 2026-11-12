# Safe Shadow ML Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Automatically learn from completed paper trades and evaluate candidate predictions without granting ML any trading authority.

**Architecture:** Extend the SQLite event store with linked shadow predictions and an auditable training checkpoint. On paper decisions, optionally score using the latest baseline-beating research candidate; when paper outcomes are labeled, update prediction evaluation and trigger gated candidate training. Existing trade rules and the independent lesson-memory path stay unchanged.

**Tech Stack:** Python, SQLite, pandas/scikit-learn/joblib optional ML dependencies, unittest.

**Spec:** `docs/superpowers/specs/2026-11-12-safe-shadow-ml.md`

## Global Constraints

- Only captured decision-time features may be used; do not fabricate legacy features.
- Training requires at least 100 labeled rows and 50 distinct mints; holdout requires at least 20 rows and 10 mints.
- Candidate must beat the existing baseline MAE on chronological, mint-disjoint holdout.
- Candidates remain research-only; no deployment or trading influence.
- LIVE trades do not produce paper ML labels.
- ML errors cannot block or alter trading operations.

## Review Focus

- Insufficient rows or mint diversity: test that auto-training remains a no-op and reports the precise gap.
- No compatible candidate or incompatible schema: test that prediction is skipped safely.
- Missing/duplicate/late labels: test that metrics do not double-count or mislink outcomes.
- Model/store exception at an entry or close: test that normal paper processing proceeds.
- LIVE position close: test that neither paper labeling nor ML training is triggered.

---

### Task 1: Persistent Shadow Prediction Records

**Files:**
- Modify: `ml/ml_base/store.py`
- Test: `ml/tests/test_store.py`

**Interfaces:**
- Produce `record_shadow_prediction(decision_id: str, candidate_id: str, estimated_return_pct: float, db_path=DEFAULT_DB) -> None`.
- Produce `shadow_metrics(db_path=DEFAULT_DB) -> dict` reporting total predictions, labeled predictions, MAE, and per-candidate totals/MAE.
- `label_outcome` must label linked predictions through their existing decision relationship without modifying the decision label semantics.

- [ ] **Step 1: Write failing store tests** for prediction persistence, label linkage, duplicate predictions, unknown decision IDs, and metrics ignoring unlabeled predictions.
- [ ] **Step 2: Run** `./venv/bin/python -m unittest ml.tests.test_store -v`; confirm the new API/tests fail before implementation.
- [ ] **Step 3: Implement** a `shadow_predictions` SQLite table keyed by decision ID, with candidate ID, estimate, and eventual evaluation derived from the joined decision outcome. Reject invalid/non-finite estimates and unknown decisions.
- [ ] **Step 4: Run** `./venv/bin/python -m unittest ml.tests.test_store -v`; all store tests pass.

### Task 2: Candidate Discovery and Shadow Inference

**Files:**
- Modify: `ml/ml_base/predict.py`
- Modify: `ml/ml_base/train.py`
- Test: `ml/tests/test_predict.py`

**Interfaces:**
- Produce `latest_candidate(model_dir=None) -> tuple[pathlib.Path, str] | None`, selecting only artifacts carrying the current schema and an accepted candidate report; candidate ID is the artifact filename.
- Extend prediction to return the candidate ID along with estimate and keep `action="RESEARCH_ONLY"`, `can_place_trade=False`.

- [ ] **Step 1: Write failing tests** for newest compatible candidate selection, incompatible/rejected artifacts being skipped, and prediction metadata retaining research-only flags.
- [ ] **Step 2: Run** `./venv/bin/python -m unittest ml.tests.test_predict -v`; confirm failures.
- [ ] **Step 3: Implement** candidate discovery using artifact metadata; retain schema validation and never load candidates into any trading decision path.
- [ ] **Step 4: Run** `./venv/bin/python -m unittest ml.tests.test_predict -v`; all prediction tests pass.

### Task 3: Gated Automatic Learning Lifecycle

**Files:**
- Create: `ml/ml_base/shadow.py`
- Modify: `dex_bot.py`
- Modify: `ml/ml_base/store.py`
- Modify: `ml/ml_base/train.py`
- Test: `ml/tests/test_bot_capture.py`
- Test: `ml/tests/test_training.py`
- Test: `ml/tests/test_shadow.py`

**Interfaces:**
- Produce `readiness(db_path=DEFAULT_DB) -> dict` in `ml/ml_base/shadow.py`, with `labeled_rows`, `labeled_mints`, `rows_needed`, `mints_needed`, and `ready`.
- Produce `on_paper_decision(decision_id: str, features: dict, db_path=DEFAULT_DB, model_dir=None) -> dict | None`; if an accepted candidate exists, predict and persist exactly one linked prediction, otherwise return `None`.
- Produce `on_paper_outcome(decision_id: str, db_path=DEFAULT_DB, output_dir=None) -> dict | None`; read the already-labeled decision and, when gates pass and at least 10 new labeled rows have accumulated since the last attempt (or no attempt exists), run the existing candidate trainer. Persist attempted row count before starting so a rejected candidate is not retried on every close/restart.
- Add a SQLite learning-state row storing the most recent attempted labeled-row count; initializing or reading it must be safe under concurrent SQLite connections.
- In `dex_bot.py`, call `on_paper_decision` after `record_decision` and call `on_paper_outcome` only after a successful `label_outcome`. Both calls are best-effort; their results must never enter trade logic.

- [ ] **Step 1: Write failing lifecycle tests** for exact readiness gaps, below-gate no-training, training at the initial gate and after each additional 10 labeled rows, prediction linking, a rejected attempt not retried without 10 more rows, inference/training errors, and no LIVE training/labeling.
- [ ] **Step 2: Run** `./venv/bin/python -m unittest ml.tests.test_bot_capture ml.tests.test_training -v`; confirm failures.
- [ ] **Step 3: Implement** optional shadow prediction after paper decision capture and gated training after paper outcome labeling. Persist the last attempted training row count so restarts do not retry unchanged data. Keep expensive ML imports inside this optional path and catch failures.
- [ ] **Step 4: Run** `./venv/bin/python -m unittest ml.tests.test_bot_capture ml.tests.test_training -v`; lifecycle tests pass.

### Task 4: Full Regression and Data Readiness

**Files:**
- Modify only if required by test findings: files above.

- [ ] **Step 1: Run** `./venv/bin/python -m unittest discover -s ml/tests -v`; all ML tests pass.
- [ ] **Step 2: Run** the repository's existing test suite and `git diff --check`.
- [ ] **Step 3: Query the local ML database** and report labeled rows, distinct labeled mints, and exact remaining rows/mints needed before training can start; do not backfill archived rows.
- [ ] **Step 4: Review the diff** to confirm no LIVE or entry-authority path was changed.

### Task 5: Immediate Take-Profit Exit

**Files:**
- Modify: `dex_bot.py`
- Test: `ml/tests/test_exit_rules.py`

**Interfaces:**
- For paper exits, close with reason `target` when observed pool price is at or above `ref * (1 + ARMS[arm]["tp"])`.
- For LIVE exits, close with reason `target` when executable Jupiter quote value is at or above `sol_in * (1 + ARMS[arm]["tp"])`.
- Set all `max_min` values to 15 minutes. Set `(tp, trail, sl)` to fast `(0.10, 0.05, 0.10)`, slow `(0.12, 0.06, 0.12)`, dip `(0.08, 0.04, 0.10)`, and buy-flow `(0.10, 0.05, 0.10)`.

- [ ] **Step 1: Test** paper immediate take-profit at the configured threshold, paper non-exit below it, and LIVE exit using executable quote value.
- [ ] **Step 2: Run** `./venv/bin/python -m unittest discover -s ml/tests -p 'test_exit_rules.py' -v`; all tests pass.
- [ ] **Step 3: Preserve** existing trailing fallback, stop, liquidity-collapse, and time-exit tests/behavior.
