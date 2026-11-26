# Shared Paper Memory Implementation Plan

> **For agentic workers:** Use native task-by-task implementation. Steps use checkbox syntax for tracking.

**Goal:** Share paper outcomes and lessons across bot instances and automatically tune bounded PAPER-only strategy profiles.

**Architecture:** PostgreSQL is the shared source of truth when `DATABASE_URL` is set; retain SQLite for offline tests and research. Store paper decision/outcome records centrally and derive shared lessons from them. Extend the existing regime-based adaptive ranker to select existing strategy arms in PAPER only; do not tune arbitrary thresholds or touch LIVE behavior.

**Tech Stack:** Python, PostgreSQL, `psycopg`, existing SQLite test/research store, unittest.

**Spec:** `docs/superpowers/specs/shared-paper-memory.md`

## Global Constraints

- Never let learning modify LIVE eligibility or execution.
- Never modify hard safety gates, position limits, or risk limits.
- Keep legacy CSV/JSON files intact after import.
- Keep SQLite usable for offline tests.
- Treat missing database results and database outages as unavailable, not safe.

## Review Focus

- Duplicate imports or retried writes: test idempotent import and unique decision IDs.
- Concurrent bot writers: test independent inserts and consistent shared lesson reads.
- Database outage: test that new paper entries stop, open positions still close, and queued outcomes sync after recovery.
- Sparse or biased outcomes: test minimum sample and unique-mint thresholds.
- PAPER/LIVE boundary: test that profile activation cannot affect live entries, sizing, or exits.

---

### Task 1: Shared database backend

**Files:**
- Modify: `ml/ml_base/store.py`
- Modify: `requirements.txt`
- Modify: `.env.example`
- Test: `ml/tests/test_store.py`

**Interfaces:**
- Add `DATABASE_URL`; PostgreSQL is selected when set, SQLite remains the default for tests/offline use.
- Preserve current store function signatures and return values.

- [ ] Add tests for PostgreSQL selection, connection failure, and SQLite compatibility.
- [ ] Add a PostgreSQL connection adapter using `psycopg` and parameter syntax compatible with existing store calls.
- [ ] Add additive PostgreSQL schema setup, indexes, and uniqueness constraints for decisions/outcomes.
- [ ] Run `python -m unittest ml.tests.test_store ml.tests.test_stage7_integration`.

### Task 2: Shared memory and legacy import

**Files:**
- Modify: `memory.py`
- Modify: `dex_bot.py`
- Modify: `gui/app.py`
- Create: `ml/ml_base/migrate_memory.py`
- Test: `tests/test_memory.py`

**Interfaces:**
- Store completed paper outcomes and lesson aggregates in the selected shared DB.
- Preserve `memory.record`, `memory.cooldown`, `memory.check`, `memory.pattern`, `memory.trim`, and `memory.summary` behavior.
- Import command: `python -m ml.ml_base.migrate_memory --dry-run` or `python -m ml.ml_base.migrate_memory`.

- [ ] Add tests for shared lessons, concurrent/retried inserts, and legacy import idempotency.
- [ ] Implement database-backed lesson reads/writes while preserving existing thresholds and TTL behavior.
- [ ] Stop new PAPER entries during a shared-database outage; keep managing open positions.
- [ ] Queue closed outcomes in local SQLite during outages and retry idempotently after recovery.
- [ ] Import CSV and JSONL outcomes plus JSON lessons without deleting or rewriting source files.
- [ ] Update bot and dashboard to use shared memory; show database availability and last successful write.
- [ ] Run memory and GUI test suites against temporary SQLite; run PostgreSQL integration tests when configured.

### Task 3: PAPER-only adaptive ranking

**Files:**
- Modify: `ml/ml_base/adaptive_strategy.py`
- Modify: `dex_bot.py`
- Modify: `.env.example`
- Test: `ml/tests/test_adaptive_strategy.py`
- Test: `tests/test_paper_adaptation.py`

**Interfaces:**
- Extend `ml/ml_base/adaptive_strategy.py` to persist and retrieve a versioned ranking of existing strategy arms.
- Persist active ranking, evaluation window, evidence, and rollback state in the shared database.
- Default mode remains disabled until explicitly enabled; enabled mode changes PAPER arm selection only.

- [ ] Add tests proving minimum sample/mint gates, chronological comparison, arm-ranking validity, and rollback.
- [ ] Evaluate rankings using at least 100 completed outcomes across 50 mints.
- [ ] Activate only when net return beats baseline and maximum drawdown is no worse.
- [ ] Apply ranking only to PAPER arm selection; keep LIVE eligibility on baseline signals.
- [ ] Add automatic rollback when active ranking underperforms baseline or drawdown worsens.
- [ ] Run adaptive-strategy and paper-adaptation suites; assert live decisions and execution are unchanged when the PAPER ranking changes.

### Task 4: Operations and verification

**Files:**
- Modify: `README.md`
- Create: `docs/shared-paper-memory.md`

- [ ] Document PostgreSQL provisioning, TLS/credentials, migration, backup/restore, outage behavior, and multi-instance setup.
- [ ] Document how to enable PAPER tuning and how to reset to baseline.
- [ ] Run complete unit suites and PostgreSQL integration tests.
- [ ] Verify imported legacy files remain byte-for-byte unchanged.
