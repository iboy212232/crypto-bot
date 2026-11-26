# Paper ML Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Collect point-in-time paper-trade examples, train and evaluate an offline research model, and keep model output out of trade authorization.

**Architecture:** Retain the existing SQLite/feature-schema scaffold, move it from the confusing nested `cryptobot_ml_base/` directory to a clearly named `ml/` package without deleting its contents, then connect decision snapshots and paper outcomes to the existing position lifecycle. Training stays optional and offline; model artifacts are research candidates and are never loaded by the bot. Do not reorganize unrelated runtime files or local state in this change.

**Tech Stack:** Python standard library + SQLite for event storage; optional scikit-learn, pandas, NumPy and joblib for offline research; unittest.

**Spec:** `<downloads>/CryptoBot_Architecture_and_Implementation_Plan.md`, especially §§1–3, 5–7, 10, 12 (Phases 1–5 and 8–9), 14–15.

## Global Constraints

- “Risk controls must remain independent of AI and ML.”
- “No AI or ML component may directly sign transactions or bypass the risk manager.”
- “A model recommendation is not an authorization to trade.”
- “Existing positions must continue to be managed safely when new entries are disabled.”
- “All decisions, inputs, model versions, and execution outcomes must be auditable.”
- “The bot must fail safely when critical data is stale, contradictory, or unavailable.”
- “Paper-trading results must use realistic fees, slippage, latency, and liquidity assumptions.”
- “No live deployment should be based on a small or lucky sample of trades.”
- Keep ML dependencies optional; normal bot startup must not require them.
- Never fabricate historical entry features from current prices. Existing `dex_trades.csv` rows are outcomes-only and are not valid training examples.
- ML capture/training failures must not authorize or resize trades; the existing strategy, security, and hard risk checks remain authoritative.
- The initial model is research-only: no online inference, automatic promotion, retraining loop, or live use.
- Preserve local/untracked work. Folder cleanup in scope is a non-destructive relocation of the ML scaffold only; do not delete `venv/`, state/log files, `.env`, or unrelated files.

## Review Focus

- **Missing or invalid market fields:** record explicit nulls only where the schema permits; reject malformed required features. Test absent/NaN/infinite values.
- **Restart between entry and exit:** persist the decision ID with paper position state and label it once after close. Test reopen/recovery and duplicate label attempts.
- **Multiple strategies on one mint:** preserve one decision per strategy but group all rows from a mint into one chronological validation side. Test no mint leakage.
- **Unavailable SQLite or optional ML package:** trading remains on existing rules; log a clear warning, and offline commands report actionable errors. Test optional imports and store failure paths.
- **Small, skewed, or non-improving data:** refuse to train/save a candidate unless sample gates and holdout-vs-baseline checks pass. Test insufficient data and rejected candidate.

---

## File Structure

- Move `cryptobot_ml_base/ml_base/` to `ml/ml_base/` and `cryptobot_ml_base/tests/` to `ml/tests/`, preserving source content; remove the now-empty old wrapper directory only after confirming every file has a destination.
- Move `cryptobot_ml_base/requirements-ml.txt` to `ml/requirements-ml.txt`; keep optional ML dependencies out of root `requirements.txt`.
- Move/update `cryptobot_ml_base/README.md` and `INTEGRATION_NOTES.md` into `ml/README.md` and `ml/INTEGRATION_NOTES.md`.
- Modify `dex_bot.py` only at paper-position creation and paper close/restore integration points; do not change entry authorization or risk sizing.
- Modify `.gitignore` to ignore only generated ML DB/WAL/model/report artifacts under `ml/data/` and `ml/models/`.
- Update root `README.md` with the ML package location, collection behavior, setup, research commands, data limitations, and non-deployment guarantee.
- Add focused tests under `ml/tests/`; keep generated local DB/models out of version control.

## Task 1: Relocate and clean the existing ML scaffold

**Files:** Move the files listed in File Structure; modify imports/CLI/docs; test `ml/tests/`.

**Interfaces:** Preserve the package APIs until later tasks: `validate_features(features: dict) -> dict`, `connect(db_path=DEFAULT_DB)`, `record_decision(mint, features, ts=None, db_path=DEFAULT_DB) -> str`, `label_outcome(decision_id, net_return_pct, exit_reason, labelled_at=None, db_path=DEFAULT_DB) -> None`, `train(db_path=DEFAULT_DB, output_dir=None) -> dict`, and `predict_candidate(model_path, features) -> dict`.

- [x] **Step 1: Add relocation/import tests** proving `python -m ml.ml_base init-db --db <temp>` and `python -m unittest discover -s ml/tests -v` work from the repo root.
- [x] **Step 2: Move the scaffold** into `ml/`, update its CLI, tests and docs to the chosen invocation, and retain research-only boundaries.
- [x] **Step 3: Make generated artifacts local-only** by defaulting the SQLite DB to `ml/data/ml_events.sqlite3` and ignoring only generated DB/WAL/model/report paths; do not add data files.
- [x] **Step 4: Run the relocation tests** and verify no stale references remain outside this historical plan.

## Task 2: Harden the feature/event store and trainer

**Files:** Modify `ml/ml_base/schema.py`, `ml/ml_base/store.py`, `ml/ml_base/train.py`, `ml/ml_base/predict.py`; add focused tests in `ml/tests/`.

**Interfaces:** Keep Task 1 APIs stable under `ml.ml_base`. Use feature schema version 2; add finite-number validation and deterministic training reports. No bot imports in the ML package.

- [x] **Step 1: Test numeric validation** for missing required fields, `None`, bool, NaN/infinity, and nonempty categorical values.
- [x] **Step 2: Test event lifecycle**: one decision snapshot, exactly-once outcome label, durable reopen, and sensible errors for duplicate/unknown IDs.
- [x] **Step 3: Test chronological mint-separated split** and prove a mint never appears on both train and test sides even when several arms evaluate it.
- [x] **Step 4: Implement explicit sample gates, a naive baseline, candidate-only artifact/report, and rejected-candidate behavior**; do not save an artifact if holdout is too small or the candidate fails the configured baseline gate.
- [x] **Step 5: Test candidate prediction output** is labeled `RESEARCH_ONLY` and cannot authorize trades; run the complete ML test suite.

## Task 3: Capture decision-time features and label paper outcomes

**Files:** Modify `dex_bot.py`; add integration tests under `ml/tests/` or a repo `tests/` package if the project test layout requires it.

**Interfaces:** Use `record_decision(mint, features, ts=None) -> decision_id` at the accepted paper-entry decision point; persist `decision_id` on the paper position. Use `label_outcome(decision_id, net_return_pct, exit_reason)` exactly once when `_close_position` computes finalized net paper PnL. Never label live trades as paper examples.

- [x] **Step 1: Add tests** asserting entry snapshot timing/values, persistence of the ID through state serialization, and no historical CSV backfill.
- [x] **Step 2: Map only fields actually present at decision time** from normalized pool/security/quote results; unavailable measurements remain null rather than being inferred.
- [x] **Step 3: Record snapshots only for paper positions that pass existing checks**; storage exceptions log a warning and do not change trade decisions.
- [x] **Step 4: Label from realized simulated net return after the current fee/slippage calculation**; legacy positions without a decision ID continue normally and are not backfilled.
- [x] **Step 5: Test close/restart/idempotence and run syntax/tests** without wallet calls or trade submissions.

## Task 4: Document ML workflow and perform the scoped folder cleanup

**Files:** Modify root `README.md`, `ml/README.md`, `ml/INTEGRATION_NOTES.md`, `.gitignore`.

- [x] **Step 1: Document optional installation, snapshot collection, event DB location, minimum sample limitations, chronological evaluation, and candidate-only status.**
- [x] **Step 2: Document that current historical CSV trades lack entry features and cannot be used for model training.**
- [x] **Step 3: Remove stale path references and confirm only the ML scaffold was relocated; keep unrelated root modules and local/untracked directories unchanged.**
- [x] **Step 4: Run all tests, compile bot/GUI modules, inspect `git status --short`, and verify local DB/model artifacts are not staged.**

## Acceptance Criteria

- Bot can start and manage positions with no ML dependencies installed and no ML DB available.
- Only decision-time snapshots for eligible paper entries are captured; paper outcomes are attached after close and survive restarts.
- Live trades, AI, and ML cannot override hard risk checks or alter order authorization/sizing.
- No candidate is trained on legacy outcome-only CSV rows; insufficient, leaking, or baseline-worse training data is rejected.
- A trained candidate remains offline and marked research-only; there is no auto-promotion or trading inference.
- ML files live in `ml/`; unrelated runtime/data files are not deleted or reorganized.
